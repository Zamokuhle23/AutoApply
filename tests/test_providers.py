from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.ai.providers.anthropic import AnthropicProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.ai.router import AIRouter
from app.core.errors import (
    LocalOnlyViolation,
    ProviderAuthError,
    ProviderModelNotFoundError,
    ProviderTimeoutError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from app.db.models import ProviderConfig
from app.services.activity import ActivityLog
from app.services.settings_service import set_local_only, set_routing


class Summary(BaseModel):
    summary: str = ""


def completion(content: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "id": "cmpl-1",
            "object": "chat.completion",
            "created": 0,
            "model": "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


def make_openai_provider(handler):
    transport = httpx.MockTransport(handler)
    async_client = httpx.AsyncClient(transport=transport)
    client = AsyncOpenAI(
        base_url="http://mock-openai.local/v1",
        api_key="test-key",
        http_client=async_client,
        max_retries=0,
    )
    return OpenAICompatibleProvider(
        name="Mock OpenAI", model="mock-model", base_url="http://mock-openai.local/v1", client=client
    )


@pytest.mark.asyncio
async def test_openai_compatible_text_and_health():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return completion("Hello from mock")

    provider = make_openai_provider(handler)
    text = await provider.generate_text(messages=[{"role": "user", "content": "hi"}])
    assert text == "Hello from mock"
    health = await provider.health_check()
    assert health.ok is True
    assert health.latency_ms is not None


@pytest.mark.asyncio
async def test_structured_output_single_repair():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return completion("this is not json")
        return completion(json.dumps({"summary": "repaired"}))

    provider = make_openai_provider(handler)
    result = await provider.generate_structured(
        messages=[{"role": "user", "content": "summarise"}], schema=Summary
    )
    assert isinstance(result, Summary)
    assert result.summary == "repaired"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_response_format_unsupported_retries_plain():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content)
        if calls == 1:
            assert "response_format" in body
            return httpx.Response(400, json={"error": {"message": "response_format unsupported"}})
        assert "response_format" not in body
        return completion(json.dumps({"summary": "plain json works"}))

    provider = make_openai_provider(handler)
    result = await provider.generate_structured(
        messages=[{"role": "user", "content": "hi"}], schema=Summary
    )
    assert result.summary == "plain json works"
    assert calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,expected",
    [
        (401, ProviderAuthError),
        (429, ProviderRateLimitError),
        (404, ProviderModelNotFoundError),
        (503, ProviderUnavailableError),
    ],
)
async def test_openai_errors_are_mapped(status, expected):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": f"error {status}"}})

    provider = make_openai_provider(handler)
    with pytest.raises(expected):
        await provider.generate_text(messages=[{"role": "user", "content": "hi"}])


@pytest.mark.asyncio
async def test_openai_timeout_is_mapped():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider = make_openai_provider(handler)
    with pytest.raises(ProviderTimeoutError):
        await provider.generate_text(messages=[{"role": "user", "content": "hi"}])


class FakeAnthropicMessages:
    def __init__(self, content):
        self.content = content
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=self.content)


class FakeAnthropic:
    def __init__(self, content):
        self.messages = FakeAnthropicMessages(content)


@pytest.mark.asyncio
async def test_anthropic_text_and_structured():
    text_client = FakeAnthropic([SimpleNamespace(type="text", text="Claude says hi")])
    provider = AnthropicProvider(
        name="Claude", model="claude-test", api_key="x", client=text_client
    )
    assert await provider.generate_text(messages=[{"role": "user", "content": "hi"}]) == "Claude says hi"

    tool_client = FakeAnthropic(
        [SimpleNamespace(type="tool_use", name="emit_result", input={"summary": "tool output"})]
    )
    provider = AnthropicProvider(name="Claude", model="claude-test", api_key="x", client=tool_client)
    result = await provider.generate_structured(
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "go"}],
        schema=Summary,
    )
    assert result.summary == "tool output"
    call = tool_client.messages.calls[0]
    assert call["tools"][0]["name"] == "emit_result"
    assert call["model"] == "claude-test"


class FakeAuthError(Exception):
    status_code = 401


class FailingAnthropicMessages:
    async def create(self, **kwargs):
        raise FakeAuthError("invalid x-api-key")


@pytest.mark.asyncio
async def test_anthropic_errors_are_mapped():
    client = SimpleNamespace(messages=FailingAnthropicMessages())
    provider = AnthropicProvider(name="Claude", model="claude-test", api_key="x", client=client)
    with pytest.raises(ProviderAuthError):
        await provider.generate_text(messages=[{"role": "user", "content": "hi"}])


@pytest.mark.asyncio
async def test_router_falls_back_explicitly(db, monkeypatch):
    primary = ProviderConfig(name="primary", kind="demo", model="demo", is_local=True, enabled=True)
    fallback = ProviderConfig(name="fallback", kind="demo", model="demo", is_local=True, enabled=True)
    db.add_all([primary, fallback])
    db.commit()
    db.refresh(primary)
    db.refresh(fallback)
    set_routing(
        db,
        {"default_provider_id": primary.id, "fallback_provider_id": fallback.id, "task_providers": {}},
    )

    class Stub:
        is_local = True
        model = "stub"

        def __init__(self, name):
            self.name = name

        async def generate_text(self, **kwargs):
            if self.name == "primary":
                raise ProviderUnavailableError("primary down")
            return "from fallback"

        async def generate_structured(self, **kwargs):  # pragma: no cover - unused
            raise AssertionError

        async def health_check(self):  # pragma: no cover - unused
            raise AssertionError

    monkeypatch.setattr("app.ai.router.build_provider", lambda row, key=None: Stub(row.name))
    text, used = await AIRouter(db).generate_text("job_extraction", [{"role": "user", "content": "hi"}])
    assert text == "from fallback"
    assert used.name == "fallback"
    events = [row.event for row in db.query(ActivityLog).all()]
    assert "provider_fallback" in events


@pytest.mark.asyncio
async def test_local_only_blocks_remote_without_calling_it(db, monkeypatch):
    remote = ProviderConfig(
        name="remote", kind="openai_compatible", base_url="https://api.example.com/v1",
        model="some-model", is_local=False, enabled=True,
    )
    db.add(remote)
    db.commit()
    db.refresh(remote)
    set_routing(
        db, {"default_provider_id": remote.id, "fallback_provider_id": None, "task_providers": {}}
    )
    set_local_only(db, True)

    def explode(*args, **kwargs):
        raise AssertionError("remote provider must not be constructed in local-only mode")

    monkeypatch.setattr("app.ai.router.build_provider", explode)
    with pytest.raises(LocalOnlyViolation):
        await AIRouter(db).generate_text("job_extraction", [{"role": "user", "content": "hi"}])


def test_secrets_never_returned_in_api(client):
    created = client.post(
        "/api/providers",
        json={
            "name": "Secret test",
            "kind": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "model": "some-model",
            "api_key": "sk-test-super-secret-12345",
        },
    )
    assert created.status_code == 201, created.text
    assert "sk-test-super-secret-12345" not in created.text

    listing = client.get("/api/providers")
    assert listing.status_code == 200
    assert "sk-test-super-secret-12345" not in listing.text
    assert listing.json()[0]["has_api_key"] is True

    exported = client.get("/api/export")
    assert "sk-test-super-secret-12345" not in exported.text

    logs = client.get("/api/logs")
    assert "sk-test-super-secret-12345" not in logs.text


def test_provider_crud_and_routing(client):
    first = client.post(
        "/api/providers",
        json={"name": "Local demo", "kind": "demo", "model": "demo", "is_local": True},
    )
    assert first.status_code == 201, first.text
    provider_id = first.json()["id"]

    tested = client.post(f"/api/providers/{provider_id}/test")
    assert tested.status_code == 200
    assert tested.json()["ok"] is True

    settings = client.get("/api/settings").json()
    assert settings["routing"]["default_provider_id"] == provider_id

    updated = client.put(
        "/api/settings",
        json={
            "routing": {
                "default_provider_id": provider_id,
                "fallback_provider_id": None,
                "task_providers": {"cv_tailoring": provider_id},
            },
            "scoring_weights": {"skills": 3, "experience": 2, "education": 1, "location": 1, "seniority": 1, "preferred": 1},
            "local_only": True,
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["local_only"] is True
    assert abs(sum(body["scoring_weights"].values()) - 1.0) < 0.01
    assert body["routing"]["task_providers"]["cv_tailoring"] == provider_id

    deleted = client.delete(f"/api/providers/{provider_id}")
    assert deleted.status_code == 200
    assert client.get("/api/settings").json()["routing"]["default_provider_id"] is None


def test_ollama_defaults_are_local_and_v1():
    from app.ai.providers.ollama import OllamaProvider

    provider = OllamaProvider(name="Ollama", model="some-local-model", base_url="http://localhost:11434")
    assert provider.is_local is True
    assert provider.base_url == "http://localhost:11434/v1"
    assert provider.model == "some-local-model"


def test_opencode_go_provider_defaults_and_session_header():
    from app.ai.providers import build_provider
    from app.ai.providers.opencode_go import OpenCodeGoProvider

    provider = OpenCodeGoProvider(name="Go", model="deepseek-v4.1-flash")
    assert provider.base_url == "https://opencode.ai/inference/go/v1"
    assert provider.session_id
    assert provider.extra_headers["x-opencode-session"] == provider.session_id

    zen = OpenCodeGoProvider(
        name="Go Zen", model="kimi-k3", base_url="https://opencode.ai/zen/go/v1"
    )
    assert zen.extra_headers["x-opencode-session"] == zen.session_id

    payg = OpenCodeGoProvider(
        name="Models PAYG", model="kimi-k3", base_url="https://opencode.ai/inference/openai/v1"
    )
    assert "x-opencode-session" not in payg.extra_headers

    row = ProviderConfig(
        id=42,
        name="Go subscription",
        kind="opencode_go",
        base_url="",
        model="deepseek-v4.1-flash",
        enabled=True,
        is_local=False,
        timeout=60,
        temperature=0.2,
        max_tokens=None,
        extra_headers={},
    )
    built = build_provider(row, "sk-opencode-test")
    assert isinstance(built, OpenCodeGoProvider)
    assert built.base_url == "https://opencode.ai/inference/go/v1"
    assert built.extra_headers["x-opencode-session"] == built.session_id


def test_opencode_go_api_requires_key_and_defaults_base_url(client):
    missing_key = client.post(
        "/api/providers",
        json={"name": "Go no key", "kind": "opencode_go", "model": "deepseek-v4.1-flash"},
    )
    assert missing_key.status_code == 422

    created = client.post(
        "/api/providers",
        json={
            "name": "Go",
            "kind": "opencode_go",
            "model": "deepseek-v4.1-flash",
            "api_key": "sk-opencode-test-key",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "opencode_go"
    assert body["base_url"] == "https://opencode.ai/inference/go/v1"
    assert body["has_api_key"] is True
    assert "sk-opencode-test-key" not in created.text


def test_full_chat_completions_url_is_normalized(client):
    created = client.post(
        "/api/providers",
        json={
            "name": "Full endpoint",
            "kind": "openai_compatible",
            "base_url": "https://opencode.ai/inference/openai/v1/chat/completions",
            "model": "deepseek-v4.1-flash-free",
            "api_key": "sk-test",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["base_url"] == "https://opencode.ai/inference/openai/v1"


def test_openai_compatible_go_url_gets_session_header():
    from app.ai.providers import build_provider

    row = ProviderConfig(
        id=7,
        name="Go as generic",
        kind="openai_compatible",
        base_url="https://opencode.ai/inference/go/v1",
        model="deepseek-v4.1-flash",
        enabled=True,
        is_local=False,
        timeout=60,
        temperature=0.2,
        max_tokens=None,
        extra_headers={},
    )
    provider = build_provider(row, "sk-test")
    assert "x-opencode-session" in provider.extra_headers
    assert provider.extra_headers["x-opencode-session"]
