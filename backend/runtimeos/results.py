"""Typed execution results and MCP error normalization."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class ExecStatus(str, Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    BLOCKED = "BLOCKED"
    PENDING_APPROVAL = "PENDING_APPROVAL"


class ErrorType(str, Enum):
    TIMEOUT = "timeout"
    TRANSPORT = "transport"          # server process down, broken pipe, connection refused
    TOOL_ERROR = "tool_error"        # tool raised / returned isError
    MALFORMED = "malformed_output"   # output claimed JSON but did not parse
    CIRCUIT_OPEN = "circuit_open"
    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGS = "invalid_arguments"


# Errors worth retrying: the next attempt may succeed without any change.
TRANSIENT = {ErrorType.TIMEOUT, ErrorType.TRANSPORT, ErrorType.TOOL_ERROR}


@dataclass
class ToolResult:
    status: ExecStatus
    data: Any = None
    error: Optional[str] = None
    error_type: Optional[ErrorType] = None
    attempts: int = 0
    latency_ms: float = 0.0
    cached: bool = False
    idempotent_replay: bool = False
    truncated: bool = False
    provenance: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == ExecStatus.SUCCESS

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["error_type"] = self.error_type.value if self.error_type else None
        return d


def classify_exception(exc: BaseException) -> ErrorType:
    import asyncio
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return ErrorType.TIMEOUT
    name = type(exc).__name__.lower()
    if any(k in name for k in ("closedresource", "brokenresource", "endofstream", "connection", "brokenpipe")):
        return ErrorType.TRANSPORT
    return ErrorType.TOOL_ERROR


def parse_call_result(res: Any) -> tuple[Optional[Any], Optional[ErrorType], Optional[str]]:
    """Normalize an mcp CallToolResult into (data, error_type, error_message)."""
    texts = [c.text for c in (getattr(res, "content", None) or []) if getattr(c, "type", "") == "text"]
    text = "\n".join(texts)
    if getattr(res, "isError", False):
        return None, ErrorType.TOOL_ERROR, (text or "tool reported an error")[:500]
    structured = getattr(res, "structuredContent", None)
    if structured is not None:
        # FastMCP wraps non-object returns as {"result": ...}
        if set(structured.keys()) == {"result"}:
            structured = structured["result"]
        if isinstance(structured, str):
            return _parse_text(structured)
        return structured, None, None
    return _parse_text(text)


def _parse_text(text: str):
    s = text.strip()
    if s.startswith("{") or s.startswith("["):
        try:
            return json.loads(s), None, None
        except json.JSONDecodeError as e:
            return None, ErrorType.MALFORMED, f"tool returned malformed JSON: {e.msg} at pos {e.pos}"
    return s, None, None
