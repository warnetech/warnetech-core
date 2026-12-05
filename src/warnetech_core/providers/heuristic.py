"""Deterministic local provider that needs no API key, server, or model download.

It returns simple structured outputs for AGI planning/reasoning/reflection prompts
and a plain echo-style answer otherwise. This enables offline CLI runs.
"""

from __future__ import annotations

import json
import time

from ..registry import ModelSpec
from ..types import CompletionRequest, CompletionResponse, EmbeddingRequest, EmbeddingResponse, TokenUsage
from .base import Provider
from .echo import estimate_tokens, hash_embedding


class HeuristicProvider(Provider):
    name = "heuristic"

    async def complete(self, request: CompletionRequest, spec: ModelSpec) -> CompletionResponse:
        started = time.perf_counter()
        system = (request.system_prompt() or "").lower()
        last_user = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        text = self._make_text(system, last_user)
        prompt_chars = sum(len(m.content) for m in request.messages) + len(request.system_prompt() or "")
        usage = TokenUsage(input_tokens=estimate_tokens("x" * prompt_chars), output_tokens=estimate_tokens(text))
        return CompletionResponse(
            text=text,
            model_alias=spec.alias,
            provider=self.name,
            provider_model=spec.provider_model,
            usage=usage,
            cost_usd=0.0,
            latency_ms=(time.perf_counter() - started) * 1000,
            finish_reason="stop",
        )

    def _make_text(self, system: str, user: str) -> str:
        if "task planner" in system or "decompose it into concrete tasks" in system:
            goal = user
            for line in user.splitlines():
                if line.lower().startswith("goal:"):
                    goal = line.split(":", 1)[1].strip() or goal
                    break
            return json.dumps([{"title": goal[:80] or "Complete goal", "description": goal, "depends_on": []}])
        if "reasoning engine" in system:
            question = user.split("Question:\n", 1)[-1].strip()
            answer = question or user.strip() or "Done."
            return "\n".join([
                json.dumps({"step": 1, "thought": f"Understand the task: {answer[:200]}", "confidence": 0.7}),
                json.dumps({"conclusion": answer[:1000], "confidence": 0.7}),
            ])
        if "critical evaluator" in system:
            # accept by default for deterministic local mode
            return json.dumps({
                "critiques": [],
                "overall_quality": 0.8,
                "should_retry": False,
                "revised_output": None,
            })
        # generic chat fallback
        return user.strip()[:2000]

    async def embed(self, request: EmbeddingRequest, spec: ModelSpec) -> EmbeddingResponse:
        started = time.perf_counter()
        dims = spec.dimensions or 256
        vectors = [hash_embedding(text, dims) for text in request.inputs]
        usage = TokenUsage(input_tokens=sum(estimate_tokens(t) for t in request.inputs))
        return EmbeddingResponse(
            vectors=vectors,
            model_alias=spec.alias,
            provider=self.name,
            provider_model=spec.provider_model,
            usage=usage,
            cost_usd=0.0,
            latency_ms=(time.perf_counter() - started) * 1000,
            dimensions=dims,
        )
