from __future__ import annotations

import asyncio
from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.ai.base import AIProvider, ProviderHealth
from app.ai.providers import build_provider, looks_local
from app.core.config import get_settings
from app.core.errors import (
    LocalOnlyViolation,
    NoProviderConfigured,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    ValidationFailure,
)
from app.core.logging import get_logger
from app.core.security import secret_store
from app.db.models import ProviderConfig
from app.services.activity import log_activity
from app.services.settings_service import get_routing, is_local_only

log = get_logger(__name__)

M = TypeVar("M", bound=BaseModel)
RETRYABLE = (ProviderTimeoutError, ProviderUnavailableError)


class AIRouter:
    """Resolves a provider per task and enforces privacy + fallback policy."""

    def __init__(self, db: Session):
        self.db = db
        self.settings = get_settings()
        self.routing = get_routing(db)
        self.local_only = is_local_only(db)

    # -- resolution ---------------------------------------------------------
    def _row(self, provider_id: int | None) -> ProviderConfig | None:
        if not provider_id:
            return None
        row = self.db.get(ProviderConfig, provider_id)
        if row is None or not row.enabled:
            return None
        return row

    def provider_row(self, task: str) -> ProviderConfig | None:
        override = self.routing.get("task_providers", {}).get(task)
        return self._row(override) or self._row(self.routing.get("default_provider_id"))

    def fallback_row(self, task: str) -> ProviderConfig | None:
        return self._row(self.routing.get("fallback_provider_id"))

    def available(self, task: str) -> bool:
        return self.provider_row(task) is not None

    def describe(self, task: str) -> dict:
        row = self.provider_row(task)
        if row is None:
            return {"configured": False, "task": task}
        return {
            "configured": True,
            "task": task,
            "id": row.id,
            "name": row.name,
            "model": row.model,
            "kind": row.kind,
            "is_local": self._is_local(row),
        }

    # -- helpers ------------------------------------------------------------
    def _is_local(self, row: ProviderConfig) -> bool:
        if row.kind in {"ollama", "demo"}:
            return True
        return bool(row.is_local) or looks_local(row.base_url)

    def _build(self, row: ProviderConfig) -> AIProvider:
        if not self._is_local(row):
            if self.local_only:
                raise LocalOnlyViolation(
                    f"Local-only mode is enabled. '{row.name}' is a remote provider and was not called."
                )
            if not self.settings.allow_remote_ai:
                raise LocalOnlyViolation(
                    "Remote AI calls are disabled by configuration (AUTOAPPLY_ALLOW_REMOTE_AI=false)."
                )
        api_key = secret_store.get(row.api_key_ref)
        return build_provider(row, api_key)

    async def _retry(self, provider: AIProvider, fn, task: str):
        attempts = 2
        last_error: ProviderError | None = None
        for index in range(attempts):
            try:
                return await fn(provider)
            except ProviderError as exc:
                last_error = exc
                if not isinstance(exc, RETRYABLE) or index == attempts - 1:
                    raise
                delay = 0.25 * (2**index)
                log.warning(
                    "Transient provider error (%s) for task=%s; retrying in %.2fs",
                    exc.code,
                    task,
                    delay,
                )
                await asyncio.sleep(delay)
        assert last_error is not None
        raise last_error

    async def _run(self, task: str, call, *, allow_fallback: bool = True):
        primary = self.provider_row(task)
        if primary is None:
            raise NoProviderConfigured(
                "No AI provider is configured for this task. Add one in Settings or use the "
                "heuristic (non-AI) workflow."
            )
        try:
            result = await self._retry(self._build(primary), call, task)
            return result, primary
        except LocalOnlyViolation:
            raise
        except ProviderError as exc:
            fallback = self.fallback_row(task)
            if not allow_fallback or fallback is None or fallback.id == primary.id:
                raise
            log.warning(
                "AI fallback: task=%s primary=%s failed (%s) -> fallback=%s",
                task,
                primary.name,
                exc.code,
                fallback.name,
            )
            log_activity(
                self.db,
                "provider_fallback",
                f"Task '{task}' fell back from '{primary.name}' to '{fallback.name}' "
                f"after: {exc.message}",
                level="warning",
                meta={
                    "task": task,
                    "primary": primary.name,
                    "fallback": fallback.name,
                    "primary_is_local": self._is_local(primary),
                    "fallback_is_local": self._is_local(fallback),
                    "error": exc.code,
                },
            )
            result = await self._retry(self._build(fallback), call, task)
            return result, fallback

    # -- public API ---------------------------------------------------------
    async def generate_text(
        self,
        task: str,
        messages: list[dict],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        allow_fallback: bool = True,
    ) -> tuple[str, ProviderConfig]:
        async def call(provider: AIProvider):
            return await provider.generate_text(
                messages=messages, temperature=temperature, max_tokens=max_tokens
            )

        text, row = await self._run(task, call, allow_fallback=allow_fallback)
        return str(text), row

    async def generate_structured(
        self,
        task: str,
        messages: list[dict],
        schema: type[M],
        *,
        temperature: float = 0.1,
        max_tokens: int | None = None,
        allow_fallback: bool = True,
    ) -> tuple[M, ProviderConfig]:
        async def call(provider: AIProvider):
            return await provider.generate_structured(
                messages=messages, schema=schema, temperature=temperature, max_tokens=max_tokens
            )

        result, row = await self._run(task, call, allow_fallback=allow_fallback)
        return result, row

    async def test_provider(self, row: ProviderConfig) -> ProviderHealth:
        try:
            provider = self._build(row)
        except ProviderError as exc:
            return ProviderHealth(ok=False, message=exc.message, model=row.model)
        return await provider.health_check()

    def require_available(self, task: str) -> None:
        if not self.available(task):
            raise ValidationFailure(
                "Configure an AI provider for this task first (Settings > AI Providers)."
            )
