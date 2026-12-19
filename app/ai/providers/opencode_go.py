from __future__ import annotations

import uuid

from app.ai.providers.openai_compatible import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://opencode.ai/inference/go/v1"
USER_AGENT = "AutoApply/0.1 (local job-search assistant)"


def session_id_for(name: str, model: str, provider_id: int | None = None) -> str:
    seed = f"autoapply:{provider_id or 0}:{name}:{model}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))


class OpenCodeGoProvider(OpenAICompatibleProvider):
    """OpenCode Go subscription (OpenAI-compatible lane).

    Go endpoints (/inference/go/v1 or /zen/go/v1) require a stable
    x-opencode-session header; AutoApply adds one automatically. The Go
    subscription covers requests to these endpoints, not /inference/openai.
    """

    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str = "",
        session_id: str | None = None,
        extra_headers: dict[str, str] | None = None,
        **kwargs,
    ) -> None:
        self.session_id = session_id or session_id_for(name, model)
        base = (base_url or DEFAULT_BASE_URL).rstrip("/")
        headers = dict(extra_headers or {})
        if "/go/" in base:
            headers.setdefault("x-opencode-session", self.session_id)
        headers.setdefault("User-Agent", USER_AGENT)
        kwargs["is_local"] = False
        super().__init__(
            name=name,
            model=model,
            base_url=base,
            extra_headers=headers,
            **kwargs,
        )
        self.extra_headers = headers
