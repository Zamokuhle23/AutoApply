from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from pydantic import BaseModel


@dataclass
class ProviderHealth:
    ok: bool
    latency_ms: float | None = None
    message: str = ""
    model: str | None = None
    extra: dict = field(default_factory=dict)


@runtime_checkable
class AIProvider(Protocol):
    """Stable application-level contract. Services never import provider SDKs."""

    name: str
    model: str
    is_local: bool

    async def generate_text(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        response_format: dict | None = None,
    ) -> str: ...

    async def generate_structured(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        schema: type[BaseModel],
        temperature: float = 0.1,
        max_tokens: int | None = None,
    ) -> BaseModel: ...

    async def health_check(self) -> ProviderHealth: ...
