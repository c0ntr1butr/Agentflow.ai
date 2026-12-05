"""Intent classification: Nemotron when configured, deterministic keywords otherwise. Cached."""
from __future__ import annotations

import fnmatch
import re
import time

from .catalog import INTENTS
from .llm import NemotronLLM


def candidate_intents(allowed_tools: list[str]) -> list[str]:
    return [name for name, spec in INTENTS.items()
            if any(fnmatch.fnmatchcase(t, p) for t in spec["tools"] for p in allowed_tools)]


def keyword_intent(message: str, candidates: list[str]) -> tuple[str | None, float]:
    m = message.lower()
    scores = {i: sum(1 for k in INTENTS[i]["keywords"] if k in m) for i in candidates}
    best = max(scores, key=scores.get) if scores else None
    if not best or scores[best] == 0:
        return None, 0.0
    total = sum(scores.values())
    return best, round(scores[best] / total, 2)


class IntentClassifier:
    def __init__(self, llm: NemotronLLM):
        self.llm = llm
        self.cache: dict[str, dict] = {}

    async def classify(self, message: str, allowed_tools: list[str], use_llm: bool = True) -> dict:
        cands = candidate_intents(allowed_tools)
        key = re.sub(r"\s+", " ", message.lower().strip()) + "|" + ",".join(cands)
        if key in self.cache:
            return {**self.cache[key], "cached": True, "latency_ms": 0.0}
        t0 = time.perf_counter()
        out = {"intent": None, "confidence": 0.0, "method": "keywords", "usage": None}
        if use_llm and self.llm.enabled and cands:
            catalog = "\n".join(f"- {i}: {INTENTS[i]['description']}" for i in cands)
            try:
                data, r = await self.llm.json(
                    "You classify a user's request to a personal AI agent into exactly one intent from "
                    "the list, or null if none fits.\nIntents:\n" + catalog +
                    '\nReturn {"intent": <name or null>, "confidence": <0..1>}.', message, max_tokens=120)
                if data.get("intent") in cands or data.get("intent") is None:
                    out = {"intent": data.get("intent"), "confidence": float(data.get("confidence") or 0.0),
                           "method": f"nemotron:{self.llm.model}", "usage": r["usage"]}
            except Exception as e:  # noqa: BLE001 — fall back to keywords, recorded in method
                out["method"] = f"keywords (llm error: {type(e).__name__})"
        if out["intent"] is None:
            i, c = keyword_intent(message, cands)
            if i:
                out.update(intent=i, confidence=c)
        out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        out["cached"] = False
        self.cache[key] = {k: v for k, v in out.items() if k != "latency_ms"}
        return out
