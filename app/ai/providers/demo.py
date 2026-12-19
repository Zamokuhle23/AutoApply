from __future__ import annotations

from typing import Any

from app.ai.base import ProviderHealth
from app.ai.providers.openai_compatible import OpenAICompatibleProvider


def _demo_value(schema: dict) -> Any:
    """Fill a JSON schema with empty but valid values (offline demo provider)."""
    if "anyOf" in schema:
        options = schema["anyOf"]
        for option in options:
            if option.get("type") not in (None, "null"):
                return _demo_value(option)
        return None
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {key: _demo_value(value) for key, value in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind == "integer":
        return 0
    if kind == "number":
        return 0.0
    if kind == "boolean":
        return False
    if kind == "null":
        return None
    return ""


class DemoProvider(OpenAICompatibleProvider):
    """Offline, deterministic provider used to exercise the UI without a model."""

    def __init__(self, *, name: str = "Demo (offline)", model: str = "demo", **kwargs) -> None:
        self.name = name
        self.model = model
        self.is_local = True
        self.base_url = ""
        self.temperature = 0.0
        self.max_tokens = None
        self._client = None

    async def generate_text(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        response_format: dict | None = None,
    ) -> str:
        return (
            "This is a demo provider. Configure a local or remote AI provider to generate "
            "tailored content from your verified profile."
        )

    async def generate_structured(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        schema: type,
        temperature: float = 0.1,
        max_tokens: int | None = None,
    ):
        return schema.model_validate(_demo_value(schema.model_json_schema()))

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(ok=True, latency_ms=0.0, message="Demo provider is always available.", model=self.model)
