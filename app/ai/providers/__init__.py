from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from app.ai.providers.anthropic import AnthropicProvider
from app.ai.providers.demo import DemoProvider
from app.ai.providers.ollama import OllamaProvider
from app.ai.providers.opencode_go import OpenCodeGoProvider, session_id_for
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.core.errors import ValidationFailure
from app.db.models import ProviderConfig

PROVIDER_KIND_LABELS = {
    "openai_compatible": "OpenAI-compatible endpoint",
    "opencode_go": "OpenCode Go (subscription)",
    "ollama": "Ollama (local)",
    "anthropic": "Anthropic Claude (native)",
    "demo": "Demo (offline)",
}


def normalize_openai_base_url(url: str) -> str:
    value = (url or "").strip().rstrip("/")
    for suffix in ("/chat/completions", "/completions"):
        if value.endswith(suffix):
            value = value[: -len(suffix)].rstrip("/")
    return value


def looks_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith(".local")
    return address.is_private or address.is_loopback


def build_provider(row: ProviderConfig, api_key: str | None = None):
    if not row.model and row.kind != "demo":
        raise ValidationFailure("Configure a model ID for this provider before using it.")
    common = dict(
        name=row.name,
        model=row.model or "demo",
        base_url=row.base_url,
        api_key=api_key,
        timeout=row.timeout,
        temperature=row.temperature,
        max_tokens=row.max_tokens,
        extra_headers=dict(row.extra_headers or {}),
    )
    if row.kind == "opencode_go":
        return OpenCodeGoProvider(
            **common,
            session_id=session_id_for(row.name, row.model, row.id),
        )
    if row.kind == "anthropic":
        return AnthropicProvider(**common)
    if row.kind == "ollama":
        return OllamaProvider(**common)
    if row.kind == "demo":
        return DemoProvider(name=row.name, model=row.model or "demo")
    if row.kind in {"openai_compatible", "opencode_go"}:
        common["base_url"] = normalize_openai_base_url(common["base_url"])
    if row.kind == "openai_compatible":
        base = common["base_url"]
        headers = dict(common.get("extra_headers") or {})
        if ("/inference/go" in base or "/zen/go" in base) and "x-opencode-session" not in headers:
            headers["x-opencode-session"] = session_id_for(row.name, row.model, row.id)
        common["extra_headers"] = headers
        common["is_local"] = bool(row.is_local) or looks_local(row.base_url)
        return OpenAICompatibleProvider(**common)
    raise ValidationFailure(f"Unknown provider type '{row.kind}'.")
