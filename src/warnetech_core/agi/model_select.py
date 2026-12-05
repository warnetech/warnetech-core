"""Pick a model that can run without API keys when possible."""

from __future__ import annotations

import os
from typing import Any

from ..registry import ModelSpec


def pick_available_model(gateway: Any, requested: str = "chat.default") -> str:
    """Return a model alias that is runnable in this gateway.

    Preference: requested (if available) -> local Ollama installed model -> local.heuristic.
    """
    try:
        spec = gateway.registry.resolve(requested)
        if spec.provider in gateway.providers:
            return requested
    except Exception:
        pass

    env_model = os.getenv("WARNETECH_LOCAL_MODEL")
    if env_model:
        try:
            spec = gateway.registry.resolve(env_model)
            if spec.provider in gateway.providers:
                return env_model
        except Exception:
            # allow raw ollama tag via env by registering on the fly
            if "ollama" in gateway.providers:
                alias = f"local.{env_model.replace(':', '-').replace('/', '-') }"
                _ensure_ollama_alias(gateway, alias, env_model)
                return alias

    if "ollama" in gateway.providers:
        try:
            from ..runtime import OllamaCLI

            models = OllamaCLI().list_models()
            if models:
                name = models[0].name
                alias = f"local.{name.replace(':', '-').replace('/', '-')}"
                _ensure_ollama_alias(gateway, alias, name)
                return alias
        except Exception:
            pass

    # no-key deterministic fallback
    try:
        gateway.registry.resolve("local.heuristic")
    except Exception:
        gateway.registry.register(
            ModelSpec(alias="local.heuristic", provider="heuristic", provider_model="heuristic-v1", modality="chat")
        )
    return "local.heuristic"


def _ensure_ollama_alias(gateway: Any, alias: str, model_name: str) -> None:
    try:
        gateway.registry.resolve(alias)
        return
    except Exception:
        pass
    gateway.registry.register(
        ModelSpec(alias=alias, provider="ollama", provider_model=model_name, modality="chat")
    )
