"""``warnetech agi`` command group: run the AGI orchestrator from the CLI."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping
from typing import Any

from .cli_core import Command, CommandGroup, Param, report_config_errors
from .config import Settings

group = CommandGroup("agi", "run goal-directed AGI loops (plan, reason, act, reflect)")


def _emit(text: str) -> None:
    sys.stdout.write(text + "\n")


@report_config_errors
def handle_run(values: Mapping[str, Any]) -> int:
    from .agi import run_goal
    from .agi.model_select import pick_available_model

    async def run() -> int:
        settings = Settings.from_env(project=str(values.get("project") or "default"))
        gateway = values.get("_gateway") or settings.build_gateway()
        memory = values.get("_memory") or settings.build_memory(gateway)
        try:
            requested = str(values.get("model") or "chat.default")
            model = pick_available_model(gateway, requested)
            result = await run_goal(
                gateway,
                memory,
                str(values["goal"]),
                project=str(values.get("project") or "default"),
                model=model,
                max_cycles=int(str(values.get("cycles") or "8")),
                workspace=".",
            )
            sys.stderr.write(f"[agi model: {model}]\n")
            _emit(result.summary)
            for t in result.plan.tasks:
                if t.result:
                    _emit(f"- {t.title}: {t.result[:200]}")
            return 0 if result.success else 1
        finally:
            await memory.aclose()
            await gateway.aclose()

    return asyncio.run(run())


group.register(
    Command(
        "run",
        "run a goal through plan/reason/act/reflect loop (auto-selects local no-key model)",
        handle_run,
        (
            Param("goal", help="the goal to accomplish"),
            Param("model", required=False, default="chat.default", help="model alias"),
            Param("project", required=False, default="default", help="project name"),
            Param("cycles", required=False, default="8", help="max cycles"),
        ),
    )
)
