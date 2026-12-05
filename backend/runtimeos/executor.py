"""Secure MCP execution: timeouts, bounded retries, circuit breakers, idempotency, caching."""
from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from .results import ExecStatus, ErrorType, ToolResult, TRANSIENT, classify_exception, parse_call_result


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    cooldown_s: float = 15.0
    state: str = "closed"           # closed | open | half_open
    failures: int = 0
    opened_at: float = 0.0
    total_failures: int = 0
    total_calls: int = 0

    def allow(self) -> bool:
        if self.state == "open":
            if time.time() - self.opened_at >= self.cooldown_s:
                self.state = "half_open"
                return True
            return False
        return True

    def record(self, ok: bool):
        self.total_calls += 1
        if ok:
            self.failures, self.state = 0, "closed"
            return
        self.failures += 1
        self.total_failures += 1
        if self.state == "half_open" or self.failures >= self.failure_threshold:
            self.state, self.opened_at = "open", time.time()


class TTLCache:
    def __init__(self):
        self._d: dict[str, tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any:
        v = self._d.get(key)
        if v and v[0] > time.time():
            self.hits += 1
            return v[1]
        if v:
            del self._d[key]
        self.misses += 1
        return None

    def put(self, key: str, value: Any, ttl: float):
        self._d[key] = (time.time() + ttl, value)

    def invalidate_prefix(self, prefix: str):
        for k in [k for k in self._d if k.startswith(prefix)]:
            del self._d[k]

    def clear(self):
        self._d.clear()
        self.hits = self.misses = 0

    @property
    def hit_rate(self) -> float:
        n = self.hits + self.misses
        return round(self.hits / n, 3) if n else 0.0


RawCall = Callable[[str, str, dict, float], Awaitable[Any]]


@dataclass
class ExecPolicy:
    timeout_s: float = 3.0
    max_retries: int = 2
    backoff_base_s: float = 0.1
    cache_ttl_s: float = 0.0          # 0 → no caching
    retry_allowed: bool = True        # False for non-idempotent writes without a key


class Executor:
    def __init__(self, raw_call: RawCall):
        self._raw = raw_call
        self.breakers: dict[str, CircuitBreaker] = {}
        self.cache = TTLCache()
        self.idempotency: dict[str, ToolResult] = {}
        self.stats = {"calls": 0, "retries": 0, "timeouts": 0, "failures": 0, "circuit_rejections": 0}

    def breaker(self, qualified: str) -> CircuitBreaker:
        return self.breakers.setdefault(qualified, CircuitBreaker())

    @staticmethod
    def cache_key(server: str, tool: str, tool_hash: str, args: dict) -> str:
        return f"{server}.{tool}:{tool_hash}:{json.dumps(args, sort_keys=True, default=str)}"

    async def execute(self, server: str, tool: str, args: dict, pol: ExecPolicy, *,
                      tool_hash: str = "", idempotency_key: Optional[str] = None) -> ToolResult:
        q = f"{server}.{tool}"
        t0 = time.perf_counter()
        if idempotency_key and idempotency_key in self.idempotency:
            prev = self.idempotency[idempotency_key]
            return ToolResult(**{**prev.__dict__, "idempotent_replay": True, "latency_ms": 0.0, "attempts": 0})

        ck = self.cache_key(server, tool, tool_hash, args) if pol.cache_ttl_s > 0 else None
        if ck:
            hit = self.cache.get(ck)
            if hit is not None:
                return ToolResult(ExecStatus.SUCCESS, data=hit, cached=True, attempts=0,
                                  latency_ms=round((time.perf_counter() - t0) * 1000, 3))

        br = self.breaker(q)
        if not br.allow():
            self.stats["circuit_rejections"] += 1
            return ToolResult(ExecStatus.FAILED, error=f"circuit open for {q} after repeated failures; "
                              f"retry after {br.cooldown_s:.0f}s cooldown", error_type=ErrorType.CIRCUIT_OPEN,
                              latency_ms=round((time.perf_counter() - t0) * 1000, 3))

        attempts, last_err, last_type = 0, None, None
        max_attempts = 1 + (pol.max_retries if pol.retry_allowed else 0)
        while attempts < max_attempts:
            attempts += 1
            self.stats["calls"] += 1
            try:
                res = await self._raw(server, tool, args, pol.timeout_s)
                data, et, err = parse_call_result(res)
            except BaseException as e:  # noqa: BLE001
                if isinstance(e, asyncio.CancelledError) and not isinstance(e, asyncio.TimeoutError):
                    raise
                data, et, err = None, classify_exception(e), (str(e) or type(e).__name__)[:300]
            if et is None:
                br.record(True)
                result = ToolResult(ExecStatus.SUCCESS, data=data, attempts=attempts,
                                    latency_ms=round((time.perf_counter() - t0) * 1000, 3))
                if ck:
                    self.cache.put(ck, data, pol.cache_ttl_s)
                if idempotency_key:
                    self.idempotency[idempotency_key] = result
                return result
            br.record(False)
            last_err, last_type = err, et
            if et == ErrorType.TIMEOUT:
                self.stats["timeouts"] += 1
                last_err = f"tool did not respond within {pol.timeout_s}s"
            if et not in TRANSIENT or et == ErrorType.TIMEOUT or not br.allow():
                break  # timeouts are not retried: the call may still be running upstream
            if attempts < max_attempts:
                self.stats["retries"] += 1
                await asyncio.sleep(pol.backoff_base_s * (2 ** (attempts - 1)) * (1 + random.random() * 0.2))
        self.stats["failures"] += 1
        status = ExecStatus.TIMEOUT if last_type == ErrorType.TIMEOUT else ExecStatus.FAILED
        return ToolResult(status, error=last_err, error_type=last_type, attempts=attempts,
                          latency_ms=round((time.perf_counter() - t0) * 1000, 3))
