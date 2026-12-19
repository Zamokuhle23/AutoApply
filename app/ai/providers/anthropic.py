from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from anthropic import AsyncAnthropic
from pydantic import BaseModel

from app.ai.base import ProviderHealth
from app.ai.structured_output import json_schema_prompt, parse_structured
from app.core.errors import (
    EmptyResponseError,
    InvalidStructuredOutput,
    ProviderAuthError,
    ProviderContextLengthError,
    ProviderError,
    ProviderModelNotFoundError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.core.logging import get_logger

log = get_logger(__name__)

DEFAULT_MAX_TOKENS = 4096


def map_anthropic_exception(exc: Exception) -> ProviderError:
    name = type(exc).__name__.lower()
    message = str(exc) or name
    status = getattr(exc, "status_code", None)
    lowered = message.lower()
    if isinstance(exc, ProviderError):
        return exc
    if status in (401, 403) or "authentication" in name or "permission" in name:
        return ProviderAuthError("Anthropic rejected the API key.")
    if status == 429 or "ratelimit" in name:
        return ProviderRateLimitError(
            "Anthropic is rate limiting requests. Try again later or pick another provider."
        )
    if "context" in lowered and ("length" in lowered or "window" in lowered):
        return ProviderContextLengthError("The request exceeded Claude's context window.")
    if status == 404 or "notfound" in name:
        return ProviderModelNotFoundError("The Claude model ID was not found.")
    if "timeout" in name or "timed out" in lowered:
        return ProviderTimeoutError("Anthropic timed out.")
    if status is not None and status >= 500:
        return ProviderUnavailableError("Anthropic is unavailable (server error).")
    if "connection" in name:
        return ProviderUnavailableError("Could not connect to Anthropic.")
    return ProviderError(f"Anthropic request failed: {message[:300]}")


def _split_system(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts: list[str] = []
    chat: list[dict] = []
    for message in messages:
        content = message.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        if message.get("role") == "system":
            system_parts.append(content)
        else:
            role = "assistant" if message.get("role") == "assistant" else "user"
            if chat and chat[-1]["role"] == role:
                chat[-1]["content"] += "\n\n" + content
            else:
                chat.append({"role": role, "content": content})
    if not chat:
        chat = [{"role": "user", "content": "Proceed."}]
    return "\n\n".join(part for part in system_parts if part), chat


class AnthropicProvider:
    """Native Claude adapter using the official Anthropic SDK."""

    def __init__(
        self,
        *,
        name: str,
        model: str,
        api_key: str | None,
        base_url: str = "",
        timeout: float = 60.0,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        extra_headers: dict[str, str] | None = None,
        client: Any | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.is_local = False
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens or DEFAULT_MAX_TOKENS
        self._client = client or AsyncAnthropic(
            api_key=api_key or "",
            base_url=base_url or None,
            timeout=timeout,
            max_retries=0,
            default_headers=extra_headers or None,
        )

    def _request_kwargs(self, temperature: float, max_tokens: int | None) -> dict:
        return {
            "max_tokens": max_tokens or self.max_tokens,
            "temperature": temperature if temperature is not None else self.temperature,
        }

    async def generate_text(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        response_format: dict | None = None,
    ) -> str:
        system, chat = _split_system(messages)
        try:
            response = await self._client.messages.create(
                model=model or self.model,
                system=system or "You are a helpful assistant.",
                messages=chat,
                **self._request_kwargs(temperature, max_tokens),
            )
        except Exception as exc:  # noqa: BLE001
            raise map_anthropic_exception(exc) from exc
        parts = [
            getattr(block, "text", "")
            for block in (getattr(response, "content", None) or [])
            if getattr(block, "type", "") == "text"
        ]
        text = "".join(parts).strip()
        if not text:
            raise EmptyResponseError("Anthropic returned an empty response.")
        return text

    async def generate_structured(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        schema: type[BaseModel],
        temperature: float = 0.1,
        max_tokens: int | None = None,
    ) -> BaseModel:
        system, chat = _split_system(messages)
        tool = {
            "name": "emit_result",
            "description": "Return the structured result. Do not add commentary.",
            "input_schema": schema.model_json_schema(),
        }
        try:
            response = await self._client.messages.create(
                model=model or self.model,
                system=(
                    (system + "\n\n" if system else "")
                    + "Use the emit_result tool. The JSON schema is:\n"
                    + json_schema_prompt(schema)
                ),
                messages=chat,
                tools=[tool],
                tool_choice={"type": "tool", "name": "emit_result"},
                **self._request_kwargs(temperature, max_tokens),
            )
            for block in getattr(response, "content", None) or []:
                if getattr(block, "type", "") == "tool_use":
                    return schema.model_validate(getattr(block, "input", {}) or {})
        except InvalidStructuredOutput:
            raise
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, ProviderError):
                raise
            raise map_anthropic_exception(exc) from exc
        raise InvalidStructuredOutput("Claude did not return the expected tool result.")

    async def health_check(self) -> ProviderHealth:
        started = time.perf_counter()
        try:
            await self._client.messages.create(
                model=self.model,
                system="You are a connectivity check.",
                messages=[{"role": "user", "content": "Reply with OK."}],
                max_tokens=1,
                temperature=0,
            )
            return ProviderHealth(
                ok=True,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                message="Connection succeeded.",
                model=self.model,
                extra={"checked_at": datetime.now(timezone.utc).isoformat()},
            )
        except Exception as exc:  # noqa: BLE001
            mapped = map_anthropic_exception(exc)
            return ProviderHealth(
                ok=False,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                message=mapped.message,
                model=self.model,
                extra={"checked_at": datetime.now(timezone.utc).isoformat()},
            )
