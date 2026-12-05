"""Deterministic local provider that needs no API key, server, or model download.

Provides rule-based planning/reasoning/reflection outputs so the AGI loop can run
fully offline. This is a transparent heuristic fallback, not a general LLM.
"""

from __future__ import annotations

import json
import re
import time

from ..registry import ModelSpec
from ..types import CompletionRequest, CompletionResponse, EmbeddingRequest, EmbeddingResponse, TokenUsage
from .base import Provider
from .echo import estimate_tokens, hash_embedding


def _last_user(request: CompletionRequest) -> str:
    return next((m.content for m in reversed(request.messages) if m.role == "user"), "")


def _extract_goal(text: str) -> str:
    for line in text.splitlines():
        if line.lower().startswith("goal:"):
            return line.split(":", 1)[1].strip() or text.strip()
    return text.strip()


def _split_tasks(goal: str) -> list[str]:
    parts = [p.strip(" -\t") for p in re.split(r"[\n;]|(?:\band then\b)|(?:\bthen\b)|(?:\.\s+)", goal) if p.strip()]
    # keep meaningful chunks
    parts = [p for p in parts if len(p) > 3]
    if len(parts) <= 1:
        g = goal.strip()
        return [
            f"Understand goal: {g}",
            f"Produce result for: {g}",
            f"Verify result for: {g}",
        ]
    return parts[:6]


def _answer_from_prompt(user: str) -> str:
    # Orchestrator reasoning prompt shape
    m = re.search(r"How should I accomplish this task:\s*(.*?)\n\n(.*)", user, re.S)
    if m:
        title, desc = m.group(1).strip(), m.group(2).strip()
        task = desc or title
        # simple heuristic "actions"
        lower = task.lower()
        if any(k in lower for k in ("list", "show", "find", "search")):
            return f"Inspect available information and return a clear result for: {task}"
        if any(k in lower for k in ("write", "draft", "summar", "create", "report")):
            return task
        if any(k in lower for k in ("verify", "check", "test")):
            return f"Verification checklist completed for: {task}"
        return task
    # direct question/chat
    q = user.strip()
    # remove context wrapper if present
    q = re.sub(r"<context>.*?</context>", "", q, flags=re.S).strip()
    q = re.sub(r"^User:\s*", "", q, flags=re.M).strip()
    return q[:4000] or "Done."


class HeuristicProvider(Provider):
    name = "heuristic"

    async def complete(self, request: CompletionRequest, spec: ModelSpec) -> CompletionResponse:
        started = time.perf_counter()
        system = (request.system_prompt() or "").lower()
        user = _last_user(request)
        text = self._make_text(system, user)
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
            goal = _extract_goal(user)
            tasks = _split_tasks(goal)
            return json.dumps([
                {"title": t[:80], "description": t, "depends_on": ([] if i == 0 else [tasks[i-1][:80]])}
                for i, t in enumerate(tasks)
            ])
        if "reasoning engine" in system:
            answer = _answer_from_prompt(user)
            return "\n".join([
                json.dumps({"step": 1, "thought": f"Identify required outcome: {answer[:180]}", "confidence": 0.72}),
                json.dumps({"step": 2, "thought": "Use available context/tools and produce the result.", "confidence": 0.7}),
                json.dumps({"conclusion": answer[:4000], "confidence": 0.74}),
            ])
        if "critical evaluator" in system:
            # pass when there is substantive output
            out = ""
            m = re.search(r"Output to evaluate:\n(.*?)(?:\n\nEvaluation criteria:|\Z)", user, re.S)
            if m:
                out = m.group(1).strip()
            ok = len(out) >= 10
            return json.dumps({
                "critiques": ([] if ok else [{"aspect": "completeness", "severity": "warning", "description": "Output was too short.", "suggestion": "Provide a concrete result.", "confidence": 0.7}]),
                "overall_quality": 0.82 if ok else 0.4,
                "should_retry": not ok,
                "revised_output": None,
            })
        return _answer_from_prompt(user)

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
