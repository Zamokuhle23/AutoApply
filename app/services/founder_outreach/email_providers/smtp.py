from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage as MIMEMessage
from email.utils import formataddr, formatdate, make_msgid

from app.services.founder_outreach.email_providers.base import (
    EmailMessage,
    EmailProvider,
    EmailProviderError,
    SendResult,
)


class SMTPProvider(EmailProvider):
    name = "smtp"
    capabilities = {"reply_detection": False, "bounce_detection": False, "threading": True}

    def __init__(self, settings: dict, password: str | None):
        self.settings = settings
        self.password = password

    def validate(self) -> None:
        if not self.settings.get("smtp_host"):
            raise EmailProviderError("SMTP host is required.", retryable=False)
        if not self.settings.get("from_email"):
            raise EmailProviderError("Sender email is required.", retryable=False)
        if self.settings.get("smtp_use_tls") and self.settings.get("smtp_use_ssl"):
            raise EmailProviderError("Choose STARTTLS or SSL, not both.", retryable=False)

    def _connect(self):
        self.validate()
        host = self.settings["smtp_host"]
        port = int(self.settings.get("smtp_port") or 587)
        if self.settings.get("smtp_use_ssl"):
            server = smtplib.SMTP_SSL(
                host, port, timeout=20, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            if self.settings.get("smtp_use_tls"):
                server.starttls(context=ssl.create_default_context())
        if self.settings.get("smtp_username"):
            server.login(self.settings["smtp_username"], self.password or "")
        return server

    def test_connection(self) -> tuple[bool, str]:
        try:
            server = self._connect()
            try:
                code, detail = server.noop()
            finally:
                try:
                    server.quit()
                except smtplib.SMTPException:
                    pass
            if 200 <= int(code) < 300:
                return True, "SMTP connection and authentication succeeded (no message sent)."
            return False, f"SMTP server replied: {code} {str(detail)[:120]}"
        except EmailProviderError as exc:
            return False, exc.message
        except Exception as exc:  # noqa: BLE001
            return False, f"SMTP test failed: {type(exc).__name__}: {str(exc)[:180]}"

    def send(self, message: EmailMessage) -> SendResult:
        try:
            self.validate()
        except EmailProviderError as exc:
            return SendResult(False, "failed", error=exc.message, retryable=False)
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
        try:
            server = self._connect()
        except smtplib.SMTPAuthenticationError as exc:
            return SendResult(False, "failed", error=f"SMTP authentication failed: {exc}", retryable=False)
        except Exception as exc:  # noqa: BLE001
            return SendResult(
                False,
                "failed",
                error=f"SMTP connection failed: {type(exc).__name__}: {str(exc)[:200]}",
                retryable=True,
            )
        try:
            server.send_message(mime)
        except smtplib.SMTPRecipientsRefused as exc:
            return SendResult(False, "failed", error=f"Recipient refused: {str(exc)[:200]}", retryable=False)
        except smtplib.SMTPSenderRefused as exc:
            return SendResult(False, "failed", error=f"Sender refused: {str(exc)[:200]}", retryable=False)
        except smtplib.SMTPDataError as exc:
            code = getattr(exc, "smtp_code", 0)
            return SendResult(
                False,
                "failed",
                error=f"SMTP data error {code}: {str(exc)[:200]}",
                retryable=code >= 500,
            )
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError, OSError) as exc:
            return SendResult(
                False,
                "uncertain",
                error=f"SMTP delivery uncertain: {type(exc).__name__}: {str(exc)[:200]}",
                retryable=False,
                uncertain=True,
            )
        except Exception as exc:  # noqa: BLE001
            return SendResult(
                False,
                "uncertain",
                error=f"SMTP send uncertain: {type(exc).__name__}: {str(exc)[:200]}",
                retryable=False,
                uncertain=True,
            )
        finally:
            try:
                server.quit()
            except smtplib.SMTPException:
                pass
        return SendResult(True, "accepted", provider_message_id=mime_id)
