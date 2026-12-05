import asyncio
from pathlib import Path

from warnetech_core.agi import AGIOrchestrator, Goal
from warnetech_core.agi.toolkit import build_default_tool_registry
from warnetech_core.gateway import AIGateway
from warnetech_core.memory.inmemory import InMemoryContextStore
from warnetech_core.memory.service import MemoryService
from warnetech_core.registry import ModelRegistry, ModelSpec
from warnetech_core.types import CompletionResponse, TokenUsage


class ScriptedProvider:
    name = "scripted"

    def __init__(self, texts):
        self._texts = list(texts)

    async def complete(self, request, spec):
        text = self._texts.pop(0) if self._texts else "{}"
        return CompletionResponse(
            text=text,
            model_alias=spec.alias,
            provider=self.name,
            provider_model=spec.provider_model,
            usage=TokenUsage(),
            cost_usd=0.0,
        )

    async def embed(self, request, spec):
        raise NotImplementedError

    async def aclose(self):
        return None


def _gateway(texts):
    reg = ModelRegistry()
    reg.register(ModelSpec(alias="chat.default", provider="scripted", provider_model="m", modality="chat"))
    return AIGateway({"scripted": ScriptedProvider(texts)}, registry=reg)


def test_toolkit_registers_core_tools(tmp_path: Path = Path("/tmp/opencode/agi-ws")):
    tmp_path.mkdir(parents=True, exist_ok=True)
    gw = _gateway([])
    mem = MemoryService(gw, InMemoryContextStore())
    reg = build_default_tool_registry(gateway=gw, memory=mem, project="p", workspace=tmp_path)
    names = {t.name for t in reg.list_tools()}
    assert {
        "workspace_read",
        "workspace_write",
        "workspace_list",
        "memory_recall",
        "memory_remember",
        "llm_complete",
    } <= names
    assert "run_code" not in names


def test_orchestrator_runs_offline_script(tmp_path: Path = Path("/tmp/opencode/agi-ws2")):
    tmp_path.mkdir(parents=True, exist_ok=True)
    planner_json = '[{"title":"Say hi","description":"reply","depends_on":[]}]'
    reason_json = '{"step":1,"thought":"answer","confidence":0.9}\n{"conclusion":"hello","confidence":0.9}'
    reflect_json = '{"critiques":[],"overall_quality":0.9,"should_retry":false,"revised_output":"hello"}'
    gw = _gateway([planner_json, reason_json, reflect_json])
    mem = MemoryService(gw, InMemoryContextStore())
    reg = build_default_tool_registry(gateway=gw, memory=mem, project="p", workspace=tmp_path)
    orch = AGIOrchestrator(gw, mem, tool_registry=reg, model="chat.default", project="p", max_cycles=3)
    result = asyncio.run(orch.run(Goal(description="Say hi")))
    assert result.success is True
    assert result.plan.is_complete()


if __name__ == "__main__":
    test_toolkit_registers_core_tools()
    test_orchestrator_runs_offline_script()
    print("ok")
