from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel

from app.ai.base import ProviderHealth
from app.ai.structured_output import (
    extract_json,
    json_schema_prompt,
    parse_structured,
    repair_messages,
    validate_payload,
)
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


def map_openai_exception(exc: Exception) -> ProviderError:
    name = type(exc).__name__.lower()
    message = str(exc) or name
    status = getattr(exc, "status_code", None)
    lowered = message.lower()
    if isinstance(exc, ProviderError):
        return exc
    if status in (401, 403) or "authentication" in name or "permission" in name:
        return ProviderAuthError("The provider rejected the API key or permissions.")
    if status == 429 or "ratelimit" in name or "rate limit" in lowered:
        retry_after = None
        response = getattr(exc, "response", None)
        if response is not None:
            try:
                retry_after = float(response.headers.get("retry-after", ""))
            except (TypeError, ValueError):
                retry_after = None
        return ProviderRateLimitError(
            "The provider is rate limiting requests. Try again later or choose another provider.",
            retry_after,
        )
    if "context" in lowered and ("length" in lowered or "window" in lowered or "token" in lowered):
        return ProviderContextLengthError("The request exceeded the model context window.")
    if status == 404 or "notfound" in name or ("model" in lowered and "not found" in lowered):
        return ProviderModelNotFoundError(
            "The model or endpoint was not found. Check the model ID and base URL."
        )
    if "timeout" in name or "timed out" in lowered:
        return ProviderTimeoutError("The provider timed out.")
    if status is not None and status >= 500:
        return ProviderUnavailableError("The provider is unavailable (server error).")
    if "connection" in name or "connect" in lowered or "network" in lowered:
        return ProviderUnavailableError("Could not connect to the provider endpoint.")
    return ProviderError(f"Provider request failed: {message[:300]}")


def _normalize_messages(messages: list[dict]) -> list[dict]:
    allowed = {"system", "user", "assistant"}
    normalized: list[dict] = []
    for message in messages:
        role = str(message.get("role", "user"))
        if role not in allowed:
            role = "user"
        content = message.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        normalized.append({"role": role, "content": content})
    return normalized


def _response_text(response: Any) -> str:
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            text = getattr(item, "text", None)
            if text:
                parts.append(text)
        return "".join(parts)
    return ""


class OpenAICompatibleProvider:
    """Works with OpenRouter, Ollama, LM Studio, gateways and local servers."""

    supports_json_schema = True

    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 60.0,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        extra_headers: dict[str, str] | None = None,
        is_local: bool = False,
        client: Any | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.is_local = is_local
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_headers = extra_headers or {}
        self._client = client or AsyncOpenAI(
            base_url=base_url or None,
            api_key=api_key or "not-needed",
            timeout=timeout,
            max_retries=0,
            default_headers=extra_headers or None,
        )

    async def _chat(
        self,
        *,
        model: str | None,
        messages: list[dict],
        temperature: float,
        max_tokens: int | None,
        response_format: dict | None = None,
    ):
        kwargs: dict[str, Any] = {
            "model": model or self.model,
            "messages": _normalize_messages(messages),
            "temperature": temperature if temperature is not None else self.temperature,
        }
        token_limit = max_tokens or self.max_tokens
        if token_limit:
            kwargs["max_tokens"] = token_limit
        if response_format:
            kwargs["response_format"] = response_format
        try:
            return await self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - normalized below
            if response_format:
                log.info("Provider %s rejected response_format; retrying as plain JSON.", self.name)
                kwargs.pop("response_format", None)
                try:
                    return await self._client.chat.completions.create(**kwargs)
                except Exception as retry_exc:  # noqa: BLE001
                    raise map_openai_exception(retry_exc) from retry_exc
            raise map_openai_exception(exc) from exc

    async def generate_text(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        response_format: dict | None = None,
    ) -> str:
        response = await self._chat(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        text = _response_text(response).strip()
        if not text:
            raise EmptyResponseError("The provider returned an empty response.")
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
        prompt = [
            *messages,
            {
                "role": "user",
                "content": (
                    "Return ONLY one JSON object matching this JSON schema. "
                    "No markdown fences, no commentary.\n" + json_schema_prompt(schema)
                ),
            },
        ]
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
        }
        response = await self._chat(
            model=model,
            messages=prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        raw = _response_text(response).strip()
        try:
            return parse_structured(schema, raw)
        except InvalidStructuredOutput as first_error:
            repair = repair_messages(prompt, raw, str(first_error))
            repaired = await self._chat(
                model=model,
                messages=repair,
                temperature=0,
                max_tokens=max_tokens,
                response_format=response_format,
            )
            raw_repaired = _response_text(repaired).strip()
            try:
                return parse_structured(schema, raw_repaired)
            except InvalidStructuredOutput as second_error:
                try:
                    return validate_payload(schema, extract_json(raw_repaired))
                except InvalidStructuredOutput:
                    raise InvalidStructuredOutput(
                        "The model did not return usable structured output after one repair attempt."
                    ) from second_error

    async def health_check(self) -> ProviderHealth:
        started = time.perf_counter()
        try:
            await self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "Reply with OK."}],
                max_tokens=1,
                temperature=0,
            )
            latency = (time.perf_counter() - started) * 1000
            return ProviderHealth(
                ok=True,
                latency_ms=round(latency, 1),
                message="Connection succeeded.",
                model=self.model,
                extra={"checked_at": datetime.now(timezone.utc).isoformat()},
            )
        except Exception as exc:  # noqa: BLE001
            mapped = map_openai_exception(exc)
            return ProviderHealth(
                ok=False,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                message=mapped.message,
                model=self.model,
                extra={"checked_at": datetime.now(timezone.utc).isoformat()},
            )
