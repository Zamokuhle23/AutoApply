from __future__ import annotations

from pydantic import BaseModel, Field


class ProviderCreate(BaseModel):
    name: str
    kind: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key: str | None = None
    is_local: bool = False
    enabled: bool = True
    temperature: float = 0.2
    max_tokens: int | None = None
    timeout: float = 60.0
    context_window: int | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)


class ProviderUpdate(BaseModel):
    name: str | None = None
    kind: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    is_local: bool | None = None
    enabled: bool | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    timeout: float | None = None
    context_window: int | None = None
    extra_headers: dict[str, str] | None = None


class ProviderOut(BaseModel):
    id: int
    name: str
    kind: str
    base_url: str
    model: str
    has_api_key: bool
    is_local: bool
    enabled: bool
    temperature: float
    max_tokens: int | None
    timeout: float
    context_window: int | None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    last_test: dict = Field(default_factory=dict)


class ProviderTestResult(BaseModel):
    ok: bool
    latency_ms: float | None = None
    message: str = ""
    model: str | None = None


class RoutingSettings(BaseModel):
    default_provider_id: int | None = None
    fallback_provider_id: int | None = None
    task_providers: dict[str, int | None] = Field(default_factory=dict)


class AppSettingsOut(BaseModel):
    routing: RoutingSettings
    scoring_weights: dict[str, float]
    local_only: bool
    allow_remote_ai: bool
    provider_count: int = 0


class RoutingUpdate(BaseModel):
    routing: RoutingSettings
    scoring_weights: dict[str, float] | None = None
    local_only: bool | None = None
