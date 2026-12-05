# AGI Integration

This repo includes a composable AGI stack under `src/warnetech_core/agi/`:

- `reasoning.py` — structured reasoning
- `planning.py` — goal decomposition
- `tools.py` / `toolkit.py` — tool registry and default workspace/memory/gateway tools
- `reflection.py` — output critique
- `orchestrator.py` — plan -> reason -> act -> reflect loop
- `runtime.py` — `run_goal(...)` convenience integration entrypoint

## No-API-key local run

`warnetech agi run` auto-selects a runnable local model:

1. requested model (if provider available)
2. installed Ollama model (if Ollama is configured/running)
3. built-in deterministic `local.heuristic` (no key, no server)

Examples:

```bash
warnetech agi run "Summarize project status" --cycles 4
warnetech agi run "Summarize project status" --model local.heuristic
WARNETECH_LOCAL_MODEL=local.qwen3.5-0.8b warnetech agi run "Summarize project status"
```

## Service API

`POST /v1/agi/run` runs the same integrated loop (see `service/schemas.py` `AGIRunBody`).

## Notes

`local.heuristic` is deterministic/offline and intended for integration/testing without keys. For higher-quality autonomous results, use a local Ollama model.
