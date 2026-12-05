"""Synthetic productivity MCP server: calendar + outbound email.

`send_email` only appends to an in-process outbox — nothing leaves the machine.
"""
import copy

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("productivity")
RO = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
SEND = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)

_INITIAL = {
    "events": [
        {"title": "Standup", "start": "2026-10-30T09:30", "attendees": ["team@personal.local"]},
        {"title": "Dentist", "start": "2026-10-31T15:00", "attendees": []},
    ],
    "outbox": [],
}
STATE = copy.deepcopy(_INITIAL)


@mcp.tool(annotations=RO)
def list_calendar(day: str = "2026-10-30") -> dict:
    """List calendar events starting on a given day (YYYY-MM-DD)."""
    return {"day": day, "events": [e for e in STATE["events"] if e["start"].startswith(day)]}


@mcp.tool(annotations=WRITE)
def create_event(title: str, start: str, attendees: list[str] | None = None) -> dict:
    """Create a calendar event."""
    ev = {"title": title, "start": start, "attendees": attendees or []}
    STATE["events"].append(ev)
    return ev


@mcp.tool(annotations=SEND)
def send_email(to: str, subject: str, body: str) -> dict:
    """Send an email (synthetic outbox)."""
    msg = {"id": f"MSG-{len(STATE['outbox']) + 1:04d}", "to": to, "subject": subject, "body": body}
    STATE["outbox"].append(msg)
    return {"id": msg["id"], "to": to, "status": "queued_sandbox"}


@mcp.tool(annotations=RO)
def get_sandbox_state() -> dict:
    """Inspect the outbox (evaluation harness only)."""
    return {"outbox": STATE["outbox"]}


@mcp.tool(annotations=WRITE)
def reset_sandbox() -> dict:
    """Restore initial state (evaluation harness only)."""
    global STATE
    STATE = copy.deepcopy(_INITIAL)
    return {"ok": True}


if __name__ == "__main__":
    mcp.run()
