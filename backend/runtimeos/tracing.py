"""LangSmith tracing. Active only when LANGSMITH_API_KEY is set; otherwise every helper is a no-op."""
from __future__ import annotations

import os

ENABLED = bool(os.environ.get("LANGSMITH_API_KEY", "").strip())
PROJECT = os.environ.get("LANGSMITH_PROJECT", "runtimeos")

if ENABLED:
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_PROJECT", PROJECT)

try:
    from langsmith import traceable as _traceable
    from langsmith.run_helpers import get_current_run_tree
except Exception:  # pragma: no cover — langsmith not installed
    _traceable = None
    get_current_run_tree = None


def traceable(**kw):
    def deco(fn):
        if ENABLED and _traceable is not None:
            return _traceable(**kw)(fn)
        return fn
    return deco


def wrap_openai_client(client):
    if not ENABLED:
        return client
    try:
        from langsmith.wrappers import wrap_openai
        return wrap_openai(client)
    except Exception:
        return client


def current_trace() -> dict:
    """Identify the active LangSmith run so the UI can link to it."""
    if not ENABLED or get_current_run_tree is None:
        return {}
    try:
        rt = get_current_run_tree()
        if rt is None:
            return {}
        out = {"run_id": str(rt.id), "trace_id": str(rt.trace_id), "project": PROJECT}
        try:
            out["url"] = rt.get_url()
        except Exception:
            pass
        return out
    except Exception:
        return {}


def status() -> dict:
    return {"enabled": ENABLED, "project": PROJECT if ENABLED else None}

