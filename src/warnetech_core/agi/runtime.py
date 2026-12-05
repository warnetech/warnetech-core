"""Convenience runtime that wires gateway + memory + tools into the AGI loop."""

from __future__ import annotations

from pathlib import Path

from ..gateway import AIGateway
from ..memory.service import MemoryService
from .orchestrator import AGIOrchestrator, OrchestratorResult
from .planning import Goal
from .toolkit import build_default_tool_registry


async def run_goal(
    gateway: AIGateway,
    memory: MemoryService | None,
    goal: str | Goal,
    *,
    project: str = "default",
    model: str = "chat.default",
    max_cycles: int = 20,
    workspace: str | Path = ".",
) -> OrchestratorResult:
    """Run one goal through the integrated AGI stack."""
    from .model_select import pick_available_model

    goal_obj = Goal(description=goal) if isinstance(goal, str) else goal
    model = pick_available_model(gateway, model)
    registry = build_default_tool_registry(
        gateway=gateway, memory=memory, project=project, workspace=workspace
    )
    orchestrator = AGIOrchestrator(
        gateway,
        memory,
        tool_registry=registry,
        model=model,
        project=project,
        max_cycles=max_cycles,
    )
    return await orchestrator.run(goal_obj)
