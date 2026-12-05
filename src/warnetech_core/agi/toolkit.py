"""Build a ToolRegistry with the standard AGI + interpreter tools.

This is the integration point that makes the repo's technologies usable
by the orchestrator as one unit: workspace files, memory, gateway LLM calls,
and optional approved code execution.
"""

from __future__ import annotations

from pathlib import Path

from ..gateway import AIGateway
from ..interpreter import AuditLog, Executor, Workspace, register_interpreter_tools
from ..interpreter.policy import Approver
from ..memory.service import MemoryService
from .tools import ToolDefinition, ToolRegistry


def build_default_tool_registry(
    *,
    gateway: AIGateway | None = None,
    memory: MemoryService | None = None,
    project: str = "default",
    workspace: str | Path = "./workspace",
    approver: Approver | None = None,
    allow_exec: bool = False,
) -> ToolRegistry:
    """Return a ToolRegistry preloaded with safe, useful tools.

    ``run_code`` is registered only when ``allow_exec`` is True and an approver
    is provided, so code execution is never enabled by accident.
    """
    reg = ToolRegistry()
    ws = Workspace(workspace)
    audit = AuditLog(ws.resolve(".warnetech-audit.jsonl"))
    executor = Executor(ws) if allow_exec and approver is not None else None
    register_interpreter_tools(reg, ws, executor=executor, approver=approver, audit=audit)

    if memory is not None:
        async def memory_recall(query: str = "", limit: int = 5, task: str = "", **_: object) -> list[dict[str, object]]:
            q = query or task
            hits = await memory.recall(project, q, limit=limit)
            return [h.record.to_dict() | {"score": h.score} for h in hits]

        async def memory_remember(text: str = "", key: str | None = None, task: str = "", description: str = "", **_: object) -> dict[str, object]:
            body = text or f"{task}\n{description}".strip()
            rec = await memory.remember(project, body, key=key)
            return rec.to_dict()

        reg.register(
            ToolDefinition(
                name="memory_recall",
                description="Recall relevant memories for this project.",
                parameters={"query": {"type": "string"}, "limit": {"type": "integer"}},
                required_params=[],
                tags=["memory"],
            ),
            handler=memory_recall,
        )
        reg.register(
            ToolDefinition(
                name="memory_remember",
                description="Store a durable memory for this project.",
                parameters={"text": {"type": "string"}, "key": {"type": "string"}},
                required_params=[],
                tags=["memory"],
            ),
            handler=memory_remember,
        )

    if gateway is not None:
        async def llm_complete(prompt: str = "", model: str = "chat.default", task: str = "", description: str = "", **_: object) -> str:
            text = prompt or f"{task}\n\n{description}".strip()
            res = await gateway.complete(model, text, project=project)
            return res.text

        reg.register(
            ToolDefinition(
                name="llm_complete",
                description="Ask the configured model for a completion via the gateway.",
                parameters={"prompt": {"type": "string"}, "model": {"type": "string"}},
                required_params=[],
                tags=["llm"],
            ),
            handler=llm_complete,
        )

    return reg
