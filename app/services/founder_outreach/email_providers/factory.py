from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.core.security import secret_store
from app.services.founder_outreach.email_providers.base import EmailProvider
from app.services.founder_outreach.email_providers.gmail import GmailProvider
from app.services.founder_outreach.email_providers.smtp import SMTPProvider
from app.services.founder_outreach.provider_settings import (
    GMAIL_CLIENT_SECRET_REF,
    GMAIL_REFRESH_TOKEN_REF,
    SMTP_PASSWORD_REF,
    get_settings,
)


def build_provider(db: Session) -> EmailProvider:
    settings = get_settings(db)
    if settings.get("provider") == "gmail":
        provider = GmailProvider(
            settings,
            secret_store.get(GMAIL_CLIENT_SECRET_REF),
            secret_store.get(GMAIL_REFRESH_TOKEN_REF),
        )
    else:
        provider = SMTPProvider(settings, secret_store.get(SMTP_PASSWORD_REF))
    try:
        provider.validate()
    except Exception as exc:  # noqa: BLE001
        raise ValidationFailure(str(exc)[:300]) from exc
    return provider


def provider_available(db: Session) -> bool:
    try:
        build_provider(db)
        return True
    except ValidationFailure:
        return False
