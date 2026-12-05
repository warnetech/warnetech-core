import asyncio

from warnetech_core import build
from warnetech_core.agi import run_goal


def test_nokey_agi_run_uses_local_heuristic(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("OLLAMA_NODES", raising=False)
    monkeypatch.setenv("WARNETECH_MEMORY_BACKEND", "memory")
    monkeypatch.setenv("WARNETECH_USAGE_BACKEND", "memory")

    async def main():
        gw, mem = build(project="demo")
        try:
            result = await run_goal(gw, mem, "Create a short status update", project="demo", model="chat.default", max_cycles=2, workspace=tmp_path)
            assert result.success is True
            assert result.plan.tasks
        finally:
            await mem.aclose()
            await gw.aclose()

    asyncio.run(main())
