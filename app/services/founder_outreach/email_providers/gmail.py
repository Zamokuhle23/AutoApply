from __future__ import annotations

import base64
from email.message import EmailMessage as MIMEMessage
from email.utils import formataddr, formatdate, make_msgid

import httpx

from app.services.founder_outreach.email_providers.base import (
    EmailMessage,
    EmailProvider,
    EmailProviderError,
    SendResult,
)

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailProvider(EmailProvider):
    name = "gmail"
    capabilities = {"reply_detection": True, "bounce_detection": "partial", "threading": True}

    def __init__(self, settings: dict, client_secret: str | None, refresh_token: str | None):
        self.settings = settings
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self._access_token = ""

    def validate(self) -> None:
        if not self.settings.get("gmail_client_id") or not self.client_secret or not self.refresh_token:
            raise EmailProviderError(
                "Gmail OAuth requires a client ID, client secret and refresh token.",
                retryable=False,
            )
        if not self.settings.get("from_email"):
            raise EmailProviderError("Sender email is required.", retryable=False)

    def _access(self) -> str:
        if self._access_token:
            return self._access_token
        self.validate()
        try:
            response = httpx.post(
                TOKEN_URL,
                data={
                    "client_id": self.settings["gmail_client_id"],
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=20,
            )
        except httpx.HTTPError as exc:
            raise EmailProviderError(
                f"Gmail token request failed: {type(exc).__name__}", retryable=True
            ) from exc
        if response.status_code in (400, 401, 403):
            raise EmailProviderError("Gmail OAuth credentials were rejected.", retryable=False)
        if response.status_code >= 500 or response.status_code == 429:
            raise EmailProviderError("Gmail token service is temporarily unavailable.", retryable=True)
        try:
            token = response.json().get("access_token")
        except ValueError:
            token = None
        if not token:
            raise EmailProviderError("Gmail token response did not include an access token.", retryable=False)
        self._access_token = token
        return token

    def test_connection(self) -> tuple[bool, str]:
        try:
            token = self._access()
            response = httpx.get(
                f"{GMAIL_BASE}/profile",
                headers={"Authorization": f"Bearer {token}"},
                timeout=20,
            )
        except EmailProviderError as exc:
            return False, exc.message
        except httpx.HTTPError as exc:
            return False, f"Gmail test failed: {type(exc).__name__}: {str(exc)[:160]}"
        if response.status_code == 200:
            return True, "Gmail OAuth token and profile access succeeded (no message sent)."
        if response.status_code in (401, 403):
            # A send-only token (gmail.send) can be valid but may not be permitted
            # to read the Gmail profile. The refresh itself succeeded.
            return True, (
                "Gmail OAuth token refresh succeeded. Profile read was unavailable with "
                "the send-only scope; the first explicit test send will verify sending."
            )
        if response.status_code == 429 or response.status_code >= 500:
            return False, f"Gmail profile test returned temporary HTTP {response.status_code}."
        return False, f"Gmail profile test returned HTTP {response.status_code}."

    def send(self, message: EmailMessage) -> SendResult:
        try:
            token = self._access()
        except EmailProviderError as exc:
            return SendResult(False, "failed", error=exc.message, retryable=exc.retryable)
        mime = MIMEMessage()
        mime["Subject"] = message.subject
        mime["From"] = (
            formataddr((message.from_name, message.from_email))
            if message.from_name
            else message.from_email
        )
        mime["To"] = message.to_email
        if message.reply_to:
            mime["Reply-To"] = message.reply_to
        mime_id = message.message_id or make_msgid(
            domain=message.from_email.split("@")[-1]
            if "@" in message.from_email
            else None
        )
        mime["Message-ID"] = mime_id
        if "Date" not in mime:
            mime["Date"] = formatdate(localtime=False)
        if "MIME-Version" not in mime:
            mime["MIME-Version"] = "1.0"
        if message.in_reply_to:
            mime["In-Reply-To"] = message.in_reply_to
        if message.references:
            mime["References"] = " ".join(message.references)
        for key, value in (message.headers or {}).items():
            if key.lower() not in {"subject", "from", "to", "reply-to", "message-id", "in-reply-to", "references"}:
                mime[key] = str(value)
        mime.set_content(message.body)
        raw = base64.urlsafe_b64encode(bytes(mime)).decode("ascii")
        try:
            response = httpx.post(
                f"{GMAIL_BASE}/messages/send",
                headers={"Authorization": f"Bearer {token}"},
                json={"raw": raw},
                timeout=30,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return SendResult(
                False,
                "uncertain",
                error=f"Gmail send outcome uncertain: {type(exc).__name__}",
                retryable=False,
                uncertain=True,
            )
        except httpx.HTTPError as exc:
            return SendResult(
                False,
                "failed",
                error=f"Gmail request failed: {type(exc).__name__}",
                retryable=True,
            )
        if response.status_code in (200, 202):
            payload = response.json() if response.content else {}
            return SendResult(
                True,
                "accepted",
                provider_message_id=str(payload.get("id") or mime_id),
            )
        if response.status_code in (401, 403):
            return SendResult(False, "failed", error="Gmail authentication or scope failure.", retryable=False)
        if response.status_code == 429 or response.status_code >= 500:
            return SendResult(False, "failed", error=f"Gmail temporary error HTTP {response.status_code}.", retryable=True)
        return SendResult(
            False,
            "failed",
            error=f"Gmail send rejected with HTTP {response.status_code}.",
            retryable=False,
        )
