"""NVIDIA Nemotron via Nebius Token Factory (OpenAI-compatible API).

Configuration (env):
  NEBIUS_API_KEY    required to enable the model
  NEBIUS_BASE_URL   default https://api.tokenfactory.nebius.com/v1/
  NEMOTRON_MODEL    model id; if unset, the first model whose id contains
                    "nemotron" in GET /v1/models is used (never guessed)
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional

from . import tracing

log = logging.getLogger("runtimeos.llm")
_THINK = re.compile(r"<think>.*?</think>", re.S)


class NemotronLLM:
    def __init__(self):
        self.api_key = os.environ.get("NEBIUS_API_KEY", "").strip()
        self.base_url = os.environ.get("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1/").strip()
        self.model = os.environ.get("NEMOTRON_MODEL", "").strip()
        self.no_think = os.environ.get("NEMOTRON_NO_THINK", "1") == "1"
        self.client = None
        self.native_tools = True
        self.available: list[str] = []
        self.error = ""
        self.stats = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0, "errors": 0}

    @property
    def enabled(self) -> bool:
        return self.client is not None and bool(self.model)

    async def init(self):
        if not self.api_key:
            self.error = "NEBIUS_API_KEY not set"
            return
        try:
            from openai import AsyncOpenAI
            self.client = tracing.wrap_openai_client(
                AsyncOpenAI(api_key=self.api_key, base_url=self.base_url, timeout=60.0))
            models = await self.client.models.list()
            ids = [m.id for m in models.data]
            self.available = [i for i in ids if "nemotron" in i.lower()]
            if not self.model:
                self.model = self.available[0] if self.available else ""
                if not self.model:
                    self.error = "no Nemotron model found in /v1/models; set NEMOTRON_MODEL"
            log.info("Nemotron via Nebius: model=%s (%d nemotron models available)", self.model, len(self.available))
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"[:300]
            self.client = None
            log.warning("Nebius init failed: %s", self.error)

    def status(self) -> dict:
        return {"enabled": self.enabled, "provider": "Nebius Token Factory", "base_url": self.base_url,
                "model": self.model or None, "nemotron_models": self.available[:20],
                "native_tool_calling": self.native_tools, "error": self.error or None, "stats": self.stats}

    def _system(self, text: str) -> dict:
        return {"role": "system", "content": ("/no_think\n" if self.no_think else "") + text}

    async def chat(self, system: str, messages: list[dict], tools: Optional[list[dict]] = None,
                   max_tokens: int = 700) -> dict:
        """One completion. Returns {content, tool_calls, usage, latency_ms, model}."""
        if not self.enabled:
            raise RuntimeError("LLM not configured")
        msgs = [self._system(system)] + messages
        kwargs: dict[str, Any] = {"model": self.model, "messages": msgs, "temperature": 0.0, "max_tokens": max_tokens}
        if tools and self.native_tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        t0 = time.perf_counter()
        try:
            resp = await self.client.chat.completions.create(**kwargs)
        except Exception as e:  # noqa: BLE001
            if tools and self.native_tools and "tool" in str(e).lower():
                log.warning("native tool calling rejected (%s); switching to JSON protocol", e)
                self.native_tools = False
                return await self.chat(system, messages, tools, max_tokens)
            self.stats["errors"] += 1
            raise
        ms = (time.perf_counter() - t0) * 1000
        u = resp.usage
        usage = {"input_tokens": getattr(u, "prompt_tokens", 0) or 0,
                 "output_tokens": getattr(u, "completion_tokens", 0) or 0}
        self.stats["calls"] += 1
        self.stats["input_tokens"] += usage["input_tokens"]
        self.stats["output_tokens"] += usage["output_tokens"]
        self.stats["latency_ms"] += ms
        msg = resp.choices[0].message
        content = _THINK.sub("", msg.content or "").strip()
        calls = []
        for tc in (msg.tool_calls or []):
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_unparseable": tc.function.arguments}
            calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
        return {"content": content, "tool_calls": calls, "usage": usage,
                "latency_ms": round(ms, 1), "model": self.model, "raw_message": msg}

    async def json(self, system: str, user: str, max_tokens: int = 300) -> tuple[dict, dict]:
        """Ask for a single JSON object; tolerant of prose around it."""
        r = await self.chat(system + "\nRespond with a single JSON object only.",
                            [{"role": "user", "content": user}], max_tokens=max_tokens)
        return extract_json(r["content"]), r


def extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
