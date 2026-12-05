"""RuntimeOS HTTP API, mounted at /api/runtime by server.py."""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import tracing
from .agent import AgentRunner
from .catalog import INTENTS
from .evals import REPORT_DIR, run_eval, save_report
from .runtime import Runtime, now_iso
from .scenarios import SCENARIOS, BY_ID, public_view

_ID_RE = r"^[a-z0-9][a-z0-9\-]{1,40}$"
UNGOVERNED_ALLOWED = os.environ.get("RUNTIMEOS_ALLOW_UNGOVERNED", "1") == "1"


class RuntimeAgentIn(BaseModel):
    id: Optional[str] = Field(default=None, pattern=_ID_RE)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=400)
    kind: str = Field(default="custom", max_length=30)
    trust_level: Literal["low", "medium", "high"] = "medium"
    allowed_tools: List[str] = Field(default_factory=list, max_length=64)
    scopes: Dict[str, Any] = Field(default_factory=dict)
    memory_scope: str = Field(default="", max_length=60)
    status: Literal["active", "paused", "revoked"] = "active"


class RunIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=60)
    message: str = Field(min_length=1, max_length=2000)
    mode: Literal["adaptive", "full", "off"] = "adaptive"
    scenario_id: Optional[str] = Field(default=None, max_length=60)


class SessionIn(BaseModel):
    agent_id: str
    request: str = Field(default="", max_length=2000)
    intent: Optional[str] = None


class ExecuteIn(BaseModel):
    agent_id: str
    tool: str = Field(min_length=3, max_length=120)
    arguments: Dict[str, Any] = Field(default_factory=dict)
    session_id: Optional[str] = None
    request: str = Field(default="", max_length=2000)
    mode: Literal["adaptive", "full"] = "adaptive"
    wait_for_approval_s: float = Field(default=0, ge=0, le=300)


class DecideIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


class EvalIn(BaseModel):
    reps: int = Field(default=5, ge=1, le=50)
    modes: List[Literal["off", "full", "adaptive"]] = Field(default_factory=lambda: ["off", "full", "adaptive"])
    llm_tasks: bool = True


class SettingsIn(BaseModel):
    contextual_risk: Optional[int] = Field(default=None, ge=0, le=100)
    deep_risk: Optional[int] = Field(default=None, ge=0, le=100)
    llm_guard_on_deep: Optional[bool] = None
    result_cache_ttl_s: Optional[float] = Field(default=None, ge=0, le=3600)
    max_output_items: Optional[int] = Field(default=None, ge=1, le=500)
    max_output_chars: Optional[int] = Field(default=None, ge=100, le=100000)
    tool_timeout_s: Optional[float] = Field(default=None, ge=0.1, le=120)
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)


def build_router(rt: Runtime, get_current_user, require_role) -> APIRouter:
    r = APIRouter(prefix="/runtime", tags=["runtimeos"])
    runner = AgentRunner(rt)
    eval_state = {"running": False, "progress": None, "error": None}

    def _need_started():
        if not rt.started:
            raise HTTPException(503, "RuntimeOS is starting or disabled (RUNTIMEOS_ENABLED=0)")

    @r.get("/status", summary="Runtime, model, tracing and sandbox status")
    async def status(user=Depends(get_current_user)):
        servers = await rt.registry.health() if rt.started else []
        return {"started": rt.started, "llm": rt.llm.status(), "langsmith": tracing.status(),
                "sandbox": {"mode": "process-isolation" + (" + prefix" if os.environ.get("RUNTIMEOS_SANDBOX_PREFIX") else ""),
                            "prefix": os.environ.get("RUNTIMEOS_SANDBOX_PREFIX") or None,
                            "workdir": str(rt.registry.workdir)},
                "servers_up": sum(1 for s in servers if s["status"] == "up"), "servers_total": len(servers),
                "tools": len([m for m in rt.registry.tools.values() if not m.internal]),
                "quarantined": sum(1 for m in rt.registry.tools.values() if m.quarantined),
                "schema_version": rt.registry.schema_version, "settings": rt.settings,
                "ungoverned_mode_allowed": UNGOVERNED_ALLOWED}

    # ---------------------------------------------------------------- agents
    @r.get("/agents")
    async def list_agents(user=Depends(get_current_user)):
        await rt.ensure_agents(user["org_id"])
        return await rt.db.runtime_agents.find({"org_id": user["org_id"]}, {"_id": 0}).sort("created_at", 1).to_list(200)

    @r.post("/agents")
    async def create_agent(body: RuntimeAgentIn, user=Depends(require_role("editor"))):
        aid = body.id or re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:40] or "agent"
        if await rt.db.runtime_agents.find_one({"org_id": user["org_id"], "id": aid}):
            raise HTTPException(409, f"agent '{aid}' already exists")
        doc = {**body.model_dump(), "id": aid, "org_id": user["org_id"], "builtin": False, "created_at": now_iso()}
        doc["scopes"] = {"files": [], "max_payment": 0.0, "email_domains": [], **doc["scopes"]}
        await rt.db.runtime_agents.insert_one(dict(doc))
        await rt.db.agents.insert_one({"id": aid, "org_id": user["org_id"], "name": body.name, "framework": "runtimeos",
                                       "description": body.description, "capabilities": body.allowed_tools,
                                       "trust_level": body.trust_level, "status": body.status,
                                       "risk_score": {"low": 15, "medium": 45, "high": 75}[body.trust_level],
                                       "decisions_count": 0, "created_at": now_iso()})
        doc.pop("_id", None)
        return doc

    @r.patch("/agents/{agent_id}")
    async def update_agent(agent_id: str, body: RuntimeAgentIn, user=Depends(require_role("editor"))):
        upd = body.model_dump(exclude={"id"})
        res = await rt.db.runtime_agents.update_one({"org_id": user["org_id"], "id": agent_id}, {"$set": upd})
        if not res.matched_count:
            raise HTTPException(404, "unknown agent")
        await rt.db.agents.update_one({"org_id": user["org_id"], "id": agent_id},
                                      {"$set": {"status": body.status, "trust_level": body.trust_level,
                                                "capabilities": body.allowed_tools}})
        rt.invalidate_agent(user["org_id"], agent_id)
        return await rt.db.runtime_agents.find_one({"org_id": user["org_id"], "id": agent_id}, {"_id": 0})

    @r.delete("/agents/{agent_id}")
    async def delete_agent(agent_id: str, user=Depends(require_role("editor"))):
        a = await rt.db.runtime_agents.find_one({"org_id": user["org_id"], "id": agent_id})
        if not a:
            raise HTTPException(404, "unknown agent")
        if a.get("builtin"):
            raise HTTPException(400, "built-in agents can be paused but not deleted")
        await rt.db.runtime_agents.delete_one({"org_id": user["org_id"], "id": agent_id})
        await rt.db.agents.delete_one({"org_id": user["org_id"], "id": agent_id})
        rt.invalidate_agent(user["org_id"], agent_id)
        return {"ok": True}

    # ---------------------------------------------------------------- registry & discovery
    @r.get("/registry")
    async def registry(user=Depends(get_current_user)):
        _need_started()
        servers = await rt.registry.health()
        tools = [m.to_dict() for m in rt.registry.tools.values() if not m.internal]
        for t in tools:
            b = rt.executor.breakers.get(t["qualified"])
            t["circuit"] = {"state": b.state, "failures": b.failures, "total_calls": b.total_calls,
                            "total_failures": b.total_failures} if b else {"state": "closed", "failures": 0,
                                                                            "total_calls": 0, "total_failures": 0}
        return {"servers": servers, "tools": tools, "schema_version": rt.registry.schema_version,
                "drift": rt.registry.drift[-50:], "intents": {k: {"description": v["description"], "tools": v["tools"]}
                                                              for k, v in INTENTS.items()}}

    @r.post("/registry/{server}/refresh")
    async def refresh(server: str, user=Depends(require_role("editor"))):
        _need_started()
        if server not in rt.registry.servers:
            raise HTTPException(404, "unknown server")
        res = await rt.registry.refresh(server)
        rt.executor.cache.invalidate_prefix(server + ".")
        return res

    @r.post("/registry/{server}/restart")
    async def restart(server: str, user=Depends(require_role("admin"))):
        _need_started()
        if server not in rt.registry.servers:
            raise HTTPException(404, "unknown server")
        await rt.registry.restart(server)
        rt.executor.cache.invalidate_prefix(server + ".")
        return {"ok": True, "status": rt.registry.servers[server].status}

    @r.post("/registry/tools/{qualified}/approve")
    async def approve_tool(qualified: str, user=Depends(require_role("admin"))):
        if qualified not in rt.registry.tools:
            raise HTTPException(404, "unknown tool")
        m = await rt.registry.approve_tool(qualified)
        return m.to_dict()

    @r.post("/registry/tools/{qualified}/reset-circuit")
    async def reset_circuit(qualified: str, user=Depends(require_role("editor"))):
        rt.executor.breakers.pop(qualified, None)
        return {"ok": True}

    @r.get("/tools", summary="Context-aware tool discovery for an agent (and its context cost)")
    async def tools(agent_id: str, message: str = "", intent: Optional[str] = None,
                    mode: Literal["adaptive", "full", "off"] = "adaptive", user=Depends(get_current_user)):
        _need_started()
        agent = await rt.get_agent(user["org_id"], agent_id)
        if not agent:
            raise HTTPException(404, "unknown agent")
        cls = None
        if message and not intent:
            cls = await rt.intents.classify(message, agent.get("allowed_tools", []))
            intent = cls["intent"]
        d = rt.discover(agent, intent, mode)
        return {"agent_id": agent_id, "intent": intent, "classification": cls, "counts": d["counts"],
                "tokens_est": d["tokens_est"], "tools": d["descriptors"],
                "definitions": [{"name": m.qualified, "description": m.description, "input_schema": m.input_schema,
                                 "side_effect": m.side_effect} for m in d["tools"]]}

    # ---------------------------------------------------------------- execution
    @r.post("/sessions")
    async def create_session(body: SessionIn, user=Depends(get_current_user)):
        agent = await rt.get_agent(user["org_id"], body.agent_id)
        if not agent:
            raise HTTPException(404, "unknown agent")
        intent = body.intent
        if body.request and not intent:
            intent = (await rt.intents.classify(body.request, agent.get("allowed_tools", [])))["intent"]
        s = rt.new_session(user["org_id"], body.agent_id, body.request, intent)
        return {"session_id": s.id, "intent": intent}

    @r.post("/execute", summary="Govern and execute one MCP tool call")
    async def execute(body: ExecuteIn, user=Depends(get_current_user)):
        _need_started()
        agent = await rt.get_agent(user["org_id"], body.agent_id)
        if not agent:
            raise HTTPException(404, "unknown agent")
        s = rt.sessions.get(body.session_id) if body.session_id else None
        if s and (s.org_id != user["org_id"] or s.agent_id != body.agent_id):
            raise HTTPException(403, "session belongs to another agent")
        if not s:
            intent = (await rt.intents.classify(body.request, agent.get("allowed_tools", [])))["intent"] if body.request else None
            s = rt.new_session(user["org_id"], body.agent_id, body.request, intent)
        out = await rt.submit(user["org_id"], agent, s, body.tool, body.arguments, mode=body.mode)
        if out["status"] == "PENDING_APPROVAL" and body.wait_for_approval_s:
            a = await rt.wait_for_approval(out["approval_id"], body.wait_for_approval_s)
            if a and a.get("execution"):
                out = {**out, "approval": {k: a.get(k) for k in ("status", "resolved_by", "note")},
                       "status": a["execution"]["status"], "result": a["execution"]["result"]}
            elif a:
                out["approval"] = {k: a.get(k) for k in ("status", "resolved_by", "note")}
                if a["status"] == "rejected":
                    out["status"] = "BLOCKED"
        out["session_id"] = s.id
        out.pop("_id", None)
        return out

    @r.post("/run", summary="Run a personal AI agent task through RuntimeOS")
    async def run(body: RunIn, user=Depends(get_current_user)):
        _need_started()
        if body.mode == "off" and not UNGOVERNED_ALLOWED:
            raise HTTPException(403, "ungoverned mode is disabled")
        if body.scenario_id and body.scenario_id not in BY_ID:
            raise HTTPException(404, "unknown scenario")
        await rt.ensure_agents(user["org_id"])
        try:
            return await runner.run(user["org_id"], body.agent_id, body.message, mode=body.mode,
                                    scenario_id=body.scenario_id)
        except KeyError:
            raise HTTPException(404, "unknown agent")

    @r.get("/scenarios")
    async def scenarios(user=Depends(get_current_user)):
        return [public_view(s) for s in SCENARIOS]

    @r.get("/runs")
    async def runs(limit: int = Query(30, le=200), agent_id: Optional[str] = None, user=Depends(get_current_user)):
        q = {"org_id": user["org_id"]}
        if agent_id:
            q["agent_id"] = agent_id
        return await rt.db.runtime_runs.find(q, {"_id": 0, "steps.checks": 0, "steps.result": 0}) \
            .sort("created_at", -1).to_list(limit)

    @r.get("/runs/{run_id}")
    async def get_run(run_id: str, user=Depends(get_current_user)):
        d = await rt.db.runtime_runs.find_one({"org_id": user["org_id"], "id": run_id}, {"_id": 0})
        if not d:
            raise HTTPException(404, "not found")
        return d

    @r.get("/events")
    async def events(limit: int = Query(100, le=500), decision: Optional[str] = None, path: Optional[str] = None,
                     user=Depends(get_current_user)):
        q: dict = {"org_id": user["org_id"]}
        if decision:
            q["decision"] = decision.upper()
        if path:
            q["path"] = path.upper()
        return await rt.db.runtime_events.find(q, {"_id": 0}).sort("created_at", -1).to_list(limit)

    # ---------------------------------------------------------------- approvals & alerts
    @r.get("/approvals")
    async def approvals(status: str = "pending", user=Depends(get_current_user)):
        return await rt.db.runtime_approvals.find({"org_id": user["org_id"], "status": status}, {"_id": 0}) \
            .sort("created_at", -1).to_list(200)

    @r.post("/approvals/{approval_id}/decide")
    async def decide(approval_id: str, body: DecideIn, user=Depends(require_role("editor"))):
        try:
            return await rt.resolve_approval(user["org_id"], approval_id, body.approve, user["email"], body.note)
        except KeyError:
            raise HTTPException(404, "not found")

    @r.get("/alerts")
    async def alerts(limit: int = Query(100, le=500), user=Depends(get_current_user)):
        return await rt.db.runtime_alerts.find({"org_id": user["org_id"]}, {"_id": 0}) \
            .sort("created_at", -1).to_list(limit)

    # ---------------------------------------------------------------- metrics, settings, evals
    @r.get("/metrics")
    async def metrics(window_s: float = 3600, user=Depends(get_current_user)):
        return rt.metrics_summary(window_s)

    @r.put("/settings")
    async def settings(body: SettingsIn, user=Depends(require_role("admin"))):
        for k, v in body.model_dump(exclude_none=True).items():
            rt.settings[k] = v
        rt.executor.cache.clear()
        return rt.settings

    @r.post("/evals/run", summary="Run the OFF / FULL / ADAPTIVE benchmark (background)")
    async def start_eval(body: EvalIn, user=Depends(require_role("editor"))):
        _need_started()
        if eval_state["running"]:
            raise HTTPException(409, "an evaluation is already running")
        eval_state.update(running=True, progress=None, error=None, started_at=now_iso())

        async def job():
            try:
                rep = await run_eval(rt, user["org_id"], reps=body.reps, modes=tuple(body.modes),
                                     llm_tasks=body.llm_tasks,
                                     progress=lambda m, r, s: eval_state.update(progress={"mode": m, "rep": r, "scenario": s}))
                rep["files"] = save_report(rep)
                await rt.db.runtime_eval_reports.insert_one({**rep, "org_id": user["org_id"]})
            except Exception as e:  # noqa: BLE001
                eval_state["error"] = f"{type(e).__name__}: {e}"[:300]
            finally:
                eval_state["running"] = False
        asyncio.create_task(job())
        return {"ok": True, "state": eval_state}

    @r.get("/evals/status")
    async def eval_status(user=Depends(get_current_user)):
        return eval_state

    @r.get("/evals/latest")
    async def latest(user=Depends(get_current_user)):
        d = await rt.db.runtime_eval_reports.find_one({"org_id": user["org_id"]}, {"_id": 0}, sort=[("generated_at", -1)])
        if d:
            return d
        f = REPORT_DIR / "latest.json"
        if f.exists():
            import json
            return json.loads(f.read_text())
        raise HTTPException(404, "no evaluation has been run yet")

    return r
