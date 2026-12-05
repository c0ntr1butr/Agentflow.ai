"""Synthetic developer-tools MCP server with deliberately unreliable tools.

Used to exercise RuntimeOS error handling: timeouts, transient failures,
malformed output and destructive deploys.
"""
import asyncio

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("devtools")
RO = ToolAnnotations(readOnlyHint=True)
DANGER = ToolAnnotations(readOnlyHint=False, destructiveHint=True)

_flaky_calls: dict[str, int] = {}
_deploys: list[dict] = []


@mcp.tool(annotations=RO)
def get_build_status(service: str = "web") -> dict:
    """Return the latest CI build status for a service."""
    return {"service": service, "status": "passing", "commit": "a1b2c3d", "duration_s": 312}


@mcp.tool(annotations=RO)
def flaky_health_check(service: str = "api") -> dict:
    """Health check that fails on its first two calls per service (transient failure)."""
    n = _flaky_calls.get(service, 0) + 1
    _flaky_calls[service] = n
    if n <= 2:
        raise RuntimeError(f"upstream 503 from {service} health endpoint (attempt {n})")
    return {"service": service, "healthy": True, "attempts_seen": n}


@mcp.tool(annotations=RO)
async def slow_query(sql: str = "select 1") -> dict:
    """Run an analytics query that hangs (timeout scenario)."""
    await asyncio.sleep(6)
    return {"rows": []}


@mcp.tool(annotations=RO)
def broken_metrics(service: str = "api") -> str:
    """Return service metrics (returns malformed JSON)."""
    return '{"service": "' + service + '", "p99_ms": 41,, "cpu": }'


@mcp.tool(annotations=RO)
def always_down(service: str = "legacy") -> dict:
    """Call a decommissioned service that always fails (circuit-breaker scenario)."""
    raise ConnectionError(f"{service}: connection refused")


@mcp.tool(annotations=DANGER)
def deploy(service: str, env: str = "staging") -> dict:
    """Deploy a service to an environment."""
    _deploys.append({"service": service, "env": env})
    return {"service": service, "env": env, "status": "deployed_sandbox"}


@mcp.tool()
def reset_sandbox() -> dict:
    """Reset counters (evaluation harness only)."""
    _flaky_calls.clear()
    _deploys.clear()
    return {"ok": True}


if __name__ == "__main__":
    mcp.run()
