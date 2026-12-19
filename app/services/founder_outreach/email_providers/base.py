from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class EmailMessage:
    to_email: str
    subject: str
    body: str
    from_email: str
    from_name: str = ""
    reply_to: str = ""
    message_id: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    in_reply_to: str = ""
    references: list[str] = field(default_factory=list)


@dataclass
class SendResult:
    ok: bool
    status: str
    provider_message_id: str = ""
    error: str = ""
    retryable: bool = False
    uncertain: bool = False
    meta: dict = field(default_factory=dict)


class EmailProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, uncertain: bool = False):
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.uncertain = uncertain


class EmailProvider:
    name = "base"
    capabilities: dict = {}

    def validate(self) -> None:
        raise NotImplementedError

    def test_connection(self) -> tuple[bool, str]:
        raise NotImplementedError

    def send(self, message: EmailMessage) -> SendResult:
        raise NotImplementedError
