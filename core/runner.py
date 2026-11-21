#!/usr/bin/env python3
"""File-inbox runner: submit jobs, drain them once, or serve continuously.

No HTTP API. Configuration comes only from ``WARNETECH_INBOX_*`` environment
variables (see ``.env.example``).

Examples::

    python -m core.runner submit "Summarise the open issues"
    python -m core.runner drain
    python -m core.runner serve
    python -m core.runner status
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Callable
from typing import Any

from warnetech_core import inbox

log = logging.getLogger("warnetech.runner")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="warnetech-runner",
        description="File-inbox runner for warnetech-core goals",
    )
    sub = p.add_subparsers(dest="command")

    submit = sub.add_parser("submit", help="Drop a goal into the inbox")
    submit.add_argument("goal", nargs="+", help="Goal description")
    submit.add_argument("--model", default=None, help="Model alias (default from env)")
    submit.add_argument(
        "--idempotent",
        action="store_true",
        help="Allow retries on transient failures. Only set this if re-running is safe.",
    )

    sub.add_parser("drain", help="Process every pending job once, then exit")
    sub.add_parser("serve", help="Poll the inbox until interrupted")
    sub.add_parser("status", help="Show job counts per inbox state")
    return p


def _make_run_goal(default_model: str) -> inbox.RunGoal:
    """Return a runner that builds the gateway once and reuses it per job."""
    cache: dict[str, Any] = {}

    async def run_goal(job: inbox.Job) -> inbox.JobOutcome:
        if "orchestrator" not in cache:
            from warnetech_core.agi.orchestrator import AGIOrchestrator
            from warnetech_core.config import build

            gateway, memory = build()
            cache["gateway"] = gateway
            cache["memory"] = memory
            cache["orchestrator_cls"] = AGIOrchestrator
        from warnetech_core.agi.planning import Goal

        orchestrator = cache["orchestrator_cls"](
            cache["gateway"], cache["memory"], model=job.model or default_model
        )
        result = await orchestrator.run(Goal(description=job.description))
        return inbox.JobOutcome(success=result.success, summary=result.summary)

    return run_goal


async def _serve(
    cfg: inbox.InboxConfig,
    run_goal: inbox.RunGoal,
    *,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> None:
    """Loop until cancelled. Each pass drains the inbox, then waits."""
    while True:
        counts = await inbox.drain(cfg.root, run_goal, cfg.retry)
        if counts["done"] or counts["failed"]:
            log.info("runner_pass", extra={"counts": counts})
        await sleep(cfg.poll_seconds)


def _cmd_submit(args: argparse.Namespace, cfg: inbox.InboxConfig) -> int:
    description = " ".join(args.goal)
    job_id = inbox.submit(
        cfg.root,
        description,
        model=args.model or cfg.default_model,
        idempotent=args.idempotent,
    )
    print(job_id)
    return 0


def _cmd_drain(cfg: inbox.InboxConfig) -> int:
    run_goal = _make_run_goal(cfg.default_model)
    counts = asyncio.run(inbox.drain(cfg.root, run_goal, cfg.retry))
    print(json.dumps(counts))
    return 0 if counts["failed"] == 0 else 1


def _cmd_serve(cfg: inbox.InboxConfig) -> int:
    run_goal = _make_run_goal(cfg.default_model)
    try:
        asyncio.run(_serve(cfg, run_goal))
    except KeyboardInterrupt:
        log.info("runner_stopped")
    return 0


def _cmd_status(cfg: inbox.InboxConfig) -> int:
    print(json.dumps(inbox.status(cfg.root), sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    try:
        cfg = inbox.InboxConfig.from_env()
    except inbox.InboxConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "submit":
        return _cmd_submit(args, cfg)
    if args.command == "drain":
        return _cmd_drain(cfg)
    if args.command == "serve":
        return _cmd_serve(cfg)
    if args.command == "status":
        return _cmd_status(cfg)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
