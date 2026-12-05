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
        self.json_mode = os.environ.get("NEMOTRON_JSON_MODE", "1") == "1"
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
                   max_tokens: int = 700, response_format: Optional[dict] = None) -> dict:
        """One completion. Returns {content, tool_calls, usage, latency_ms, model}."""
        if not self.enabled:
            raise RuntimeError("LLM not configured")
        msgs = [self._system(system)] + messages
        kwargs: dict[str, Any] = {"model": self.model, "messages": msgs, "temperature": 0.0, "max_tokens": max_tokens}
        if tools and self.native_tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if response_format and self.json_mode:
            kwargs["response_format"] = response_format
        t0 = time.perf_counter()
        try:
            resp = await self.client.chat.completions.create(**kwargs)
        except Exception as e:  # noqa: BLE001
            if response_format and self.json_mode and ("response_format" in str(e).lower() or getattr(e, "status_code", None) == 400):
                log.warning("response_format rejected by provider; falling back to prompt-only JSON")
                self.json_mode = False
                return await self.chat(system, messages, tools, max_tokens, response_format)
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
        choice = resp.choices[0]
        msg = choice.message
        content = strip_think(msg.content or "")
        calls = []
        for tc in (msg.tool_calls or []):
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_unparseable": tc.function.arguments}
            calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
        return {"content": content, "tool_calls": calls, "usage": usage,
                "latency_ms": round(ms, 1), "model": self.model, "raw_message": msg,
                "finish_reason": getattr(choice, "finish_reason", None)}

    async def json(self, system: str, user: str, max_tokens: int = 300,
                   feedback: Optional[str] = None) -> tuple[dict, dict]:
        """Ask for a single JSON object; tolerant of prose/fences around it.

        `feedback` (a short, content-free error description) is appended as a
        correction request when re-asking after a rejected reply.
        """
        messages = [{"role": "user", "content": user}]
        if feedback:
            messages.append({"role": "user", "content":
                             f"Your previous reply was rejected ({feedback}). "
                             "Reply again with only the corrected JSON object."})
        r = await self.chat(system + "\nRespond with a single JSON object only. No prose, no code fences.",
                            messages, max_tokens=max_tokens, response_format={"type": "json_object"})
        parsed = extract_json(r["content"])
        # Diagnostics only: sizes and status, never model or prompt content.
        log.info("llm.json finish=%s output_tokens=%s content_chars=%d parsed=%s keys=%s",
                 r.get("finish_reason"), r["usage"].get("output_tokens"), len(r["content"]),
                 bool(parsed), sorted(parsed.keys())[:10] if parsed else [])
        return parsed, r


def strip_think(text: str) -> str:
    """Remove reasoning blocks, including an unterminated leading <think>."""
    text = _THINK.sub("", text or "")
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text.replace("</think>", "").strip()


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def extract_json(text: str) -> dict:
    """Return the first JSON object in text, or {} if none parses."""
    text = _FENCE.sub("", (text or "").strip())
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return {}
