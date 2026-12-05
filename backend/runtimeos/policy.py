"""Org policy matching shared by the classic /evaluate engine and the RuntimeOS pipeline."""
from __future__ import annotations

import re
from typing import Optional


def match_pattern(pattern: str, value: str) -> bool:
    if pattern == "*" or pattern == value:
        return True
    # simple glob: support "prefix.*" or "*.suffix"
    regex = "^" + re.escape(pattern).replace(r"\*", ".*") + "$"
    return re.fullmatch(regex, value) is not None


def cond_ok(cond: dict, ctx: dict) -> bool:
    field = cond["field"]
    op = cond["op"]
    val = cond["value"]
    got = ctx.get(field)
    try:
        if op == "equals":
            return got == val
        if op == "not_equals":
            return got != val
        if op == "contains":
            return isinstance(got, str) and str(val) in got
        if op == "gt":
            return got is not None and float(got) > float(val)
        if op == "lt":
            return got is not None and float(got) < float(val)
        if op == "in":
            return got in (val if isinstance(val, list) else [val])
        if op == "not_in":
            return got not in (val if isinstance(val, list) else [val])
    except Exception:
        return False
    return False


def first_match(policies: list[dict], agent_id: str, resource: str, action: str, ctx: dict) -> Optional[dict]:
    """First enabled policy (by priority) matching subject, resource, action and conditions."""
    for p in policies:
        if p["subject"] != "*" and p["subject"] != agent_id:
            continue
        if not match_pattern(p["resource_pattern"], resource):
            continue
        if p["action"] != "*" and p["action"] != action:
            continue
        if all(cond_ok(c, ctx) for c in p.get("conditions", [])):
            return p
    return None
