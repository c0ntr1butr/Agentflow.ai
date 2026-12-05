"""Centralized MCP registry: server lifecycle, tool metadata, integrity and health.

Each MCP server keeps its own process (isolation is preserved — servers are
never merged). RuntimeOS holds one long-lived stdio session per server so tool
discovery, schema processing and the MCP handshake happen once, not per call.
"""
from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .catalog import MCP_SERVERS, SERVERS_DIR, TOOL_CLASSES, INTERNAL_TOOLS
from .taint import scan_injection, content_hash

log = logging.getLogger("runtimeos.registry")
SANDBOX_EXEC = Path(__file__).parent / "sandbox_exec.py"


@dataclass
class ToolMeta:
    server: str
    name: str
    description: str
    input_schema: dict
    annotations: dict
    hash: str
    side_effect: str
    server_trust: str
    internal: bool = False
    quarantined: bool = False
    quarantine_reason: str = ""
    poison_score: float = 0.0

    @property
    def qualified(self) -> str:
        return f"{self.server}.{self.name}"

    @property
    def read_only(self) -> bool:
        return self.side_effect == "read"

    def summary(self, max_desc: int = 140) -> dict:
        """Compact descriptor injected into model context (context-bloat control)."""
        props = self.input_schema.get("properties", {})
        req = set(self.input_schema.get("required", []))
        desc = self.description.strip().split("\n")[0][:max_desc]
        return {"name": self.qualified, "description": desc,
                "params": {k: (v.get("type", "any") + ("" if k in req else "?")) for k, v in props.items()}}

    def to_dict(self) -> dict:
        return {"qualified": self.qualified, "server": self.server, "name": self.name,
                "description": self.description, "input_schema": self.input_schema,
                "annotations": self.annotations, "hash": self.hash, "side_effect": self.side_effect,
                "server_trust": self.server_trust, "internal": self.internal,
                "quarantined": self.quarantined, "quarantine_reason": self.quarantine_reason,
                "poison_score": self.poison_score}


def classify_side_effect(qualified: str, annotations: dict) -> str:
    if qualified in TOOL_CLASSES:
        return TOOL_CLASSES[qualified]
    if annotations.get("readOnlyHint"):
        return "read"
    if annotations.get("destructiveHint"):
        return "destructive"
    return "write"


class ServerHandle:
    def __init__(self, cfg: dict, workdir: Path):
        self.cfg = cfg
        self.name = cfg["name"]
        self.trust = cfg.get("trust", "third_party")
        self.workdir = workdir / self.name
        self.session: Optional[ClientSession] = None
        self.status = "stopped"
        self.error = ""
        self.server_info: dict = {}
        self.started_at: Optional[float] = None
        self.ping_ms: Optional[float] = None
        self.last_health: Optional[float] = None
        self.restarts = 0
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()

    def _params(self) -> StdioServerParameters:
        self.workdir.mkdir(parents=True, exist_ok=True)
        script = str(SERVERS_DIR / self.cfg["script"])
        # Scrubbed environment: no inherited secrets. Only credentials explicitly mapped
        # to this server are injected, so the model never sees them.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.workdir), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONUNBUFFERED": "1", "RUNTIMEOS_SANDBOX_ROOT": str(self.workdir / "root")}
        for target, source in (self.cfg.get("secrets") or {}).items():
            val = os.environ.get(source)
            if val:
                env[target] = val
        cmd = [sys.executable, str(SANDBOX_EXEC), "--cpu", "300", "--nofile", "256", "--",
               sys.executable, script]
        prefix = os.environ.get("RUNTIMEOS_SANDBOX_PREFIX", "").strip()
        if prefix:
            cmd = shlex.split(prefix) + cmd
        return StdioServerParameters(command=cmd[0], args=cmd[1:], env=env, cwd=str(self.workdir))

    async def start(self, timeout: float = 30.0):
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()
        self.status = "starting"
        self._task = asyncio.create_task(self._run(), name=f"mcp:{self.name}")
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
        except asyncio.TimeoutError:
            self.status, self.error = "down", "start timeout"

    async def _run(self):
        errlog = open(self.workdir.parent / f"{self.name}.stderr.log", "a") if self.workdir.parent.exists() else sys.stderr
        try:
            async with stdio_client(self._params(), errlog=errlog) as (r, w):
                async with ClientSession(r, w) as s:
                    init = await s.initialize()
                    self.server_info = {"name": init.serverInfo.name, "version": init.serverInfo.version,
                                        "protocol": init.protocolVersion}
                    self.session, self.status, self.error = s, "up", ""
                    self.started_at = time.time()
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 — record any transport failure
            self.error = f"{type(e).__name__}: {e}"[:300]
            log.warning("MCP server %s stopped: %s", self.name, self.error)
        finally:
            self.session = None
            if self.status != "stopped":
                self.status = "down"
            self._ready.set()

    async def stop(self):
        self.status = "stopped"
        self._stop.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, 5)
            except (asyncio.TimeoutError, Exception):
                self._task.cancel()

    async def ping(self) -> bool:
        if not self.session:
            return False
        t0 = time.perf_counter()
        try:
            await asyncio.wait_for(self.session.send_ping(), 3)
            self.ping_ms = round((time.perf_counter() - t0) * 1000, 2)
            self.last_health = time.time()
            return True
        except Exception as e:  # noqa: BLE001
            self.error = f"ping failed: {e}"
            return False


class MCPRegistry:
    def __init__(self, pins_store=None):
        self.workdir = Path(os.environ.get("RUNTIMEOS_WORKDIR") or tempfile.mkdtemp(prefix="runtimeos-"))
        self.servers: dict[str, ServerHandle] = {c["name"]: ServerHandle(c, self.workdir) for c in MCP_SERVERS}
        self.tools: dict[str, ToolMeta] = {}
        self.pins: dict[str, str] = {}          # qualified -> approved hash
        self.drift: list[dict] = []
        self.schema_version = 0
        self._pins_store = pins_store            # async (load() -> dict, save(q, hash))

    async def start(self):
        if self._pins_store:
            self.pins.update(await self._pins_store.load())
        await asyncio.gather(*(h.start() for h in self.servers.values()))
        await asyncio.gather(*(self.refresh(n) for n, h in self.servers.items() if h.status == "up"))

    async def stop(self):
        await asyncio.gather(*(h.stop() for h in self.servers.values()), return_exceptions=True)

    async def restart(self, name: str):
        h = self.servers[name]
        await h.stop()
        h.restarts += 1
        await h.start()
        if h.status == "up":
            await self.refresh(name)

    async def refresh(self, name: str) -> dict:
        """(Re)discover a server's tools, verify integrity against pinned hashes."""
        h = self.servers[name]
        if not h.session:
            return {"server": name, "error": "server not running"}
        res = await asyncio.wait_for(h.session.list_tools(), 10)
        seen, changes = set(), []
        for t in res.tools:
            ann = t.annotations.model_dump(exclude_none=True) if t.annotations else {}
            q = f"{name}.{t.name}"
            seen.add(q)
            h_ = content_hash({"name": t.name, "description": t.description or "",
                               "schema": t.inputSchema, "annotations": ann})
            score, findings = scan_injection(t.description or "")
            meta = ToolMeta(server=name, name=t.name, description=t.description or "",
                            input_schema=t.inputSchema or {}, annotations=ann, hash=h_,
                            side_effect=classify_side_effect(q, ann), server_trust=h.trust,
                            internal=t.name in INTERNAL_TOOLS, poison_score=score)
            if score >= 0.5:
                meta.quarantined = True
                meta.quarantine_reason = "tool description contains embedded instructions: " + \
                    ", ".join(f.kind for f in findings)
            pinned = self.pins.get(q)
            if pinned is None:
                if not meta.quarantined:
                    await self._pin(q, h_)
            elif pinned != h_:
                meta.quarantined = True
                meta.quarantine_reason = (f"tool definition changed since it was approved "
                                          f"(pinned {pinned}, now {h_}) — possible rug pull")
                changes.append({"tool": q, "old": pinned, "new": h_})
            old = self.tools.get(q)
            if old and old.hash != h_:
                changes.append({"tool": q, "old": old.hash, "new": h_})
            self.tools[q] = meta
        for q in [q for q, m in self.tools.items() if m.server == name and q not in seen]:
            changes.append({"tool": q, "removed": True})
            del self.tools[q]
        if changes:
            self.schema_version += 1
            self.drift.extend({**c, "at": time.time(), "server": name} for c in changes)
        return {"server": name, "tools": len(seen), "changes": changes}

    async def _pin(self, q: str, h_: str):
        self.pins[q] = h_
        if self._pins_store:
            await self._pins_store.save(q, h_)

    async def approve_tool(self, q: str) -> ToolMeta:
        """Operator re-approves a changed tool definition (after review)."""
        m = self.tools[q]
        await self._pin(q, m.hash)
        if m.poison_score < 0.5:
            m.quarantined, m.quarantine_reason = False, ""
        return m

    def get(self, qualified: str) -> Optional[ToolMeta]:
        return self.tools.get(qualified)

    def match(self, patterns: list[str]) -> list[ToolMeta]:
        return [m for q, m in self.tools.items()
                if not m.internal and any(fnmatch.fnmatchcase(q, p) for p in patterns)]

    async def health(self) -> list[dict]:
        out = []
        for name, h in self.servers.items():
            if h.status == "up":
                await h.ping()
            out.append({"name": name, "status": h.status, "trust": h.trust, "error": h.error,
                        "ping_ms": h.ping_ms, "server_info": h.server_info, "restarts": h.restarts,
                        "uptime_s": round(time.time() - h.started_at, 1) if h.started_at and h.status == "up" else None,
                        "description": h.cfg.get("description", ""),
                        "tools": sum(1 for m in self.tools.values() if m.server == name and not m.internal)})
        return out

    async def call_raw(self, server: str, tool: str, args: dict, timeout: float) -> Any:
        h = self.servers.get(server)
        if not h or not h.session:
            raise ConnectionError(f"MCP server '{server}' is {h.status if h else 'unknown'}")
        return await asyncio.wait_for(h.session.call_tool(tool, args), timeout)
