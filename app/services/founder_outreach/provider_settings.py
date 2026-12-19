from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.core.security import secret_store
from app.db.models import OutreachSettings
from app.services import textutils
from app.services.founder_outreach.schemas import ProviderSettingsUpdate

KEY = "email_provider"
SMTP_PASSWORD_REF = "founder-smtp-password"
GMAIL_CLIENT_SECRET_REF = "founder-gmail-client-secret"
GMAIL_REFRESH_TOKEN_REF = "founder-gmail-refresh-token"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

DEFAULTS = {
    "provider": "smtp",
    "sender_name": "",
    "from_email": "",
    "reply_to": "",
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_username": "",
    "smtp_use_tls": True,
    "smtp_use_ssl": False,
    "gmail_client_id": "",
    "gmail_redirect_uri": "http://127.0.0.1:8000/api/founder-outreach/providers/gmail/callback",
    "public_base_url": "http://127.0.0.1:8000",
    "compliance_text": "",
    "sender_jurisdiction": "",
}


def get_settings(db: Session) -> dict:
    row = db.get(OutreachSettings, 1)
    stored = row.data.get(KEY) if row and isinstance(row.data, dict) else {}
    value = dict(DEFAULTS)
    if isinstance(stored, dict):
        value.update({key: stored.get(key, value[key]) for key in DEFAULTS})
    return value


def public_settings(db: Session) -> dict:
    value = get_settings(db)
    return {
        **value,
        "has_smtp_password": bool(secret_store.get(SMTP_PASSWORD_REF)),
        "has_gmail_client_secret": bool(secret_store.get(GMAIL_CLIENT_SECRET_REF)),
        "has_gmail_refresh_token": bool(secret_store.get(GMAIL_REFRESH_TOKEN_REF)),
        "configured": bool(value.get("from_email"))
        and (
            (value.get("provider") == "smtp" and bool(value.get("smtp_host")))
            or (
                value.get("provider") == "gmail"
                and bool(value.get("gmail_client_id"))
                and bool(secret_store.get(GMAIL_CLIENT_SECRET_REF))
                and bool(secret_store.get(GMAIL_REFRESH_TOKEN_REF))
            )
        ),
    }


def save_settings(db: Session, payload: ProviderSettingsUpdate) -> dict:
    value = get_settings(db)
    values = payload.model_dump(exclude_unset=True)
    for key in DEFAULTS:
        if key in values and values[key] is not None:
            value[key] = values[key]
    value["provider"] = "gmail" if values.get("provider") == "gmail" else "smtp"
    value["sender_name"] = textutils.normalize_ws(value.get("sender_name") or "")[:200]
    value["from_email"] = textutils.normalize_ws(value.get("from_email") or "").lower()[:320]
    value["reply_to"] = textutils.normalize_ws(value.get("reply_to") or "").lower()[:320]
    value["smtp_host"] = textutils.normalize_ws(value.get("smtp_host") or "")[:255]
    value["smtp_port"] = int(value.get("smtp_port") or 587)
    value["smtp_username"] = textutils.normalize_ws(value.get("smtp_username") or "")[:320]
    value["public_base_url"] = textutils.normalize_ws(value.get("public_base_url") or "")[:500].rstrip("/")
    value["compliance_text"] = (value.get("compliance_text") or "")[:2000]
    value["sender_jurisdiction"] = textutils.normalize_ws(value.get("sender_jurisdiction") or "")[:120]
    if value["from_email"] and not EMAIL_RE.match(value["from_email"]):
        raise ValidationFailure("Sender email is invalid.")
    if value["reply_to"] and not EMAIL_RE.match(value["reply_to"]):
        raise ValidationFailure("Reply-to email is invalid.")
    if not value["public_base_url"].startswith(("http://", "https://")):
        raise ValidationFailure("Public base URL must be an HTTP(S) URL.")
    if value["smtp_use_tls"] and value["smtp_use_ssl"]:
        raise ValidationFailure("Choose SMTP STARTTLS or SSL, not both.")
    if payload.clear_password:
        secret_store.delete(SMTP_PASSWORD_REF)
    if payload.clear_gmail_tokens:
        secret_store.delete(GMAIL_CLIENT_SECRET_REF)
        secret_store.delete(GMAIL_REFRESH_TOKEN_REF)
    if payload.password:
        secret_store.set(SMTP_PASSWORD_REF, payload.password)
    if payload.client_secret:
        secret_store.set(GMAIL_CLIENT_SECRET_REF, payload.client_secret)
    if payload.refresh_token:
        secret_store.set(GMAIL_REFRESH_TOKEN_REF, payload.refresh_token)
    row = db.get(OutreachSettings, 1)
    data = dict(row.data or {}) if row else {}
    data[KEY] = value
    if row is None:
        db.add(OutreachSettings(id=1, data=data))
    else:
        row.data = data
    db.commit()
    return public_settings(db)
