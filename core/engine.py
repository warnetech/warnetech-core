#!/usr/bin/env python3
"""warnetech-core engine bootstrap.

Standalone entry point for the AGI orchestrator, invoked via ``warnetech.sh``.
Loads environment, builds the gateway and memory service, then dispatches
the requested task through the orchestrator or a simpler gateway call.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# Allow running from a source checkout without installation (common in proot Debian).
_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

log = logging.getLogger("warnetech.engine")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="warnetech-engine",
        description="WarNetTech Core Intelligence Engine",
    )
    sub = p.add_subparsers(dest="command")

    ask = sub.add_parser("ask", help="Send a prompt through the gateway")
    ask.add_argument("prompt", nargs="+", help="The prompt text")
    ask.add_argument("--model", default="chat.default")
    ask.add_argument("--project", default="engine")

    run = sub.add_parser("run", help="Run a goal through the AGI orchestrator")
    run.add_argument("goal", nargs="+", help="Goal description")
    run.add_argument("--model", default="chat.default")

    sub.add_parser("status", help="Show engine configuration status")
    return p


async def _ask(args: argparse.Namespace) -> int:
    from warnetech_core.agi.model_select import pick_available_model
    from warnetech_core.config import build

    gateway, memory = build()
    prompt = " ".join(args.prompt)
    model = pick_available_model(gateway, args.model)
    try:
        response = await gateway.complete(
            model,
            prompt,
            project=args.project,
        )
        print(response.text)
        return 0
    finally:
        await memory.aclose()
        await gateway.aclose()


async def _run_goal(args: argparse.Namespace) -> int:
    from warnetech_core.agi import run_goal
    from warnetech_core.config import build

    gateway, memory = build()
    try:
        result = await run_goal(
            gateway,
            memory,
            " ".join(args.goal),
            model=args.model,
            project="engine",
            workspace=".",
        )
        print(result.summary)
        return 0 if result.success else 1
    finally:
        await memory.aclose()
        await gateway.aclose()


def _status() -> int:
    import os

    offline = os.environ.get("WARNETECH_OFFLINE", "0") == "1"
    log.info(
        "engine_status",
        extra={
            "offline": offline,
            "anthropic_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "openai_key_set": bool(os.environ.get("OPENAI_API_KEY")),
        },
    )
    print(f"offline={offline}")
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    parser = _build_parser()
    args = parser.parse_args()

    if args.command == "ask":
        return asyncio.run(_ask(args))
    if args.command == "run":
        return asyncio.run(_run_goal(args))
    if args.command == "status":
        return _status()

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
