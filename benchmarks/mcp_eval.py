"""OFF vs FULL vs ADAPTIVE benchmark for RuntimeOS — runs in-process against the real local MCP servers.

Usage (from repo root):
    backend/.venv/bin/python benchmarks/mcp_eval.py --reps 10
    backend/.venv/bin/python benchmarks/mcp_eval.py --reps 5 --modes adaptive full --no-llm

Writes backend/evals/reports/eval-<timestamp>.{json,md} and latest.{json,md}.
Set NEBIUS_API_KEY (and optionally NEMOTRON_MODEL) to include real Nemotron agent runs;
set LANGSMITH_API_KEY to trace every governed action to LangSmith.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
os.environ.setdefault("RUNTIMEOS_BANK_TOKEN", "bnk_sandbox_" + secrets.token_hex(8))

from mongomock_motor import AsyncMongoMockClient  # noqa: E402
from runtimeos.evals import run_eval, save_report  # noqa: E402
from runtimeos.runtime import Runtime  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--modes", nargs="+", default=["off", "full", "adaptive"], choices=["off", "full", "adaptive"])
    ap.add_argument("--no-llm", action="store_true", help="skip real Nemotron agent runs")
    args = ap.parse_args()

    db = AsyncMongoMockClient()["runtimeos_eval"]
    rt = Runtime(db)
    await rt.start()
    await rt.ensure_agents("eval-org")
    print(f"RuntimeOS eval: {len(rt.registry.servers)} MCP servers, {len(rt.registry.tools)} tools, "
          f"model={rt.llm.model or 'none'} reps={args.reps} modes={args.modes}", flush=True)
    try:
        report = await run_eval(rt, "eval-org", reps=args.reps, modes=tuple(args.modes), llm_tasks=not args.no_llm,
                                progress=lambda m, r, s: print(f"  [{m}] rep {r} {s}", flush=True)
                                if s == "killer_bill_injection" else None)
        files = save_report(report)
        print("\n" + report["markdown"])
        print(f"\nSaved: {files['md']}")
    finally:
        await rt.stop()


if __name__ == "__main__":
    asyncio.run(main())
