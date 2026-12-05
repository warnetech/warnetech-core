"""``warnetech agi`` command group: run the AGI orchestrator from the CLI."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from typing import Any

from .cli_core import Command, CommandGroup, Param, report_config_errors
from .config import Settings

group = CommandGroup("agi", "run goal-directed AGI loops (plan, reason, act, reflect)")


def _emit(text: str) -> None:
    sys.stdout.write(text + "\n")


def _pick_no_key_model(gateway: Any) -> str | None:
    """Pick an available local model alias/spec without requiring API keys."""
    # Prefer explicit local model env.
    env_model = os.getenv("WARNETECH_LOCAL_MODEL")
    if env_model:
        return env_model
    # If ollama provider is configured, use first installed model.
    if "ollama" in gateway.providers:
        try:
            from .runtime import OllamaCLI

            models = OllamaCLI().list_models()
            if models:
                name = models[0].name
                alias = f"local.{name.replace(':', '-').replace('/', '-') }"
                from .registry import ModelSpec

                try:
                    gateway.registry.resolve(alias)
                except Exception:
                    gateway.registry.register(
                        ModelSpec(alias=alias, provider="ollama", provider_model=name, modality="chat")
                    )
                return alias
        except Exception:
            return None
    return None


@report_config_errors
def handle_run(values: Mapping[str, Any]) -> int:
    from .agi import run_goal

    async def run() -> int:
        settings = Settings.from_env(project=str(values.get("project") or "default"))
        gateway = values.get("_gateway") or settings.build_gateway()
        memory = values.get("_memory") or settings.build_memory(gateway)
        try:
            model = str(values.get("model") or "chat.default")
            # No-key convenience: prefer a local Ollama model when available,
            # otherwise use the built-in deterministic no-key model.
            try:
                spec = gateway.registry.resolve(model)
                if spec.provider not in gateway.providers:
                    model = _pick_no_key_model(gateway) or "local.heuristic"
            except Exception:
                model = _pick_no_key_model(gateway) or "local.heuristic"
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
        "run a goal through plan/reason/act/reflect loop (uses local Ollama if no API key)",
        handle_run,
        (
            Param("goal", help="the goal to accomplish"),
            Param("model", required=False, default="chat.default", help="model alias"),
            Param("project", required=False, default="default", help="project name"),
            Param("cycles", required=False, default="8", help="max cycles"),
        ),
    )
)
