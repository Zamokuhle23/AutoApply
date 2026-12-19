from __future__ import annotations

from app.ai.providers.openai_compatible import OpenAICompatibleProvider


class OllamaProvider(OpenAICompatibleProvider):
    """Ollama exposes an OpenAI-compatible endpoint at /v1.

    It is local by default and accepts a placeholder API key.
    """

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("api_key", "ollama")
        kwargs["is_local"] = True
        base = (kwargs.get("base_url") or "http://localhost:11434/v1").rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        kwargs["base_url"] = base
        super().__init__(**kwargs)
