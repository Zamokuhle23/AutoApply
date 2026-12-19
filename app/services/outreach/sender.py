from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.core.security import secret_store
from app.db.models import AppSetting

SMTP_KEY = "smtp_settings"
SMTP_SECRET_REF = "smtp-password"

DEFAULTS = {
    "host": "",
    "port": 587,
    "username": "",
    "from_email": "",
    "from_name": "",
    "use_tls": True,
    "use_ssl": False,
    "daily_limit": 10,
}


def get_settings(db: Session) -> dict:
    row = db.get(AppSetting, SMTP_KEY)
    value = dict(DEFAULTS)
    if row and isinstance(row.value, dict):
        value.update({key: row.value.get(key, value[key]) for key in DEFAULTS})
    return value


def save_settings(db: Session, payload) -> dict:
    value = {
        "host": (payload.host or "").strip(),
        "port": int(payload.port or 587),
        "username": (payload.username or "").strip(),
        "from_email": (payload.from_email or "").strip(),
        "from_name": (payload.from_name or "").strip(),
        "use_tls": bool(payload.use_tls),
        "use_ssl": bool(payload.use_ssl),
        "daily_limit": max(1, min(50, int(payload.daily_limit or 10))),
    }
    if value["use_tls"] and value["use_ssl"]:
        raise ValidationFailure("Choose STARTTLS or SSL, not both.")
    if value["from_email"] and ("@" not in value["from_email"] or "." not in value["from_email"].split("@")[-1]):
        raise ValidationFailure("Enter a valid From email address.")
    row = db.get(AppSetting, SMTP_KEY)
    if row is None:
        db.add(AppSetting(key=SMTP_KEY, value=value))
    else:
        row.value = value
    if payload.clear_password:
        secret_store.delete(SMTP_SECRET_REF)
    if payload.password:
        secret_store.set(SMTP_SECRET_REF, payload.password)
    db.commit()
    return value


def has_password() -> bool:
    return bool(secret_store.get(SMTP_SECRET_REF))


def public_settings(db: Session) -> dict:
    value = get_settings(db)
    password = has_password()
    configured = bool(value["host"] and value["from_email"])
    return {**value, "has_password": password, "configured": configured}


def _connect(settings: dict, password: str | None):
    host = settings["host"]
    port = int(settings["port"])
    if not host:
        raise ValidationFailure("Configure an SMTP host first.")
    if settings.get("use_ssl"):
        context = ssl.create_default_context()
        server = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
        if settings.get("use_tls"):
            server.starttls(context=ssl.create_default_context())
    if settings.get("username"):
        server.login(settings["username"], password or "")
    return server


def test_connection(db: Session) -> tuple[bool, str]:
    settings = get_settings(db)
    if not settings["host"] or not settings["from_email"]:
        return False, "SMTP host and From email must be configured."
    password = secret_store.get(SMTP_SECRET_REF)
    try:
        server = _connect(settings, password)
        try:
            code, message = server.noop()
        finally:
            try:
                server.quit()
            except smtplib.SMTPException:
                pass
        if 200 <= int(code) < 300:
            return True, "SMTP connection and authentication succeeded (no message sent)."
        return False, f"SMTP server replied: {code} {message[:150]}"
    except Exception as exc:  # noqa: BLE001
        return False, f"SMTP test failed: {type(exc).__name__}: {str(exc)[:180]}"


def send_via_smtp(settings: dict, password: str | None, *, to_email: str, subject: str, body: str) -> str:
    message = EmailMessage()
    message["Subject"] = subject
    sender = settings["from_email"]
    message["From"] = (
        formataddr((settings["from_name"], sender)) if settings.get("from_name") else sender
    )
    message["To"] = to_email
    message["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    message.set_content(body)
    server = _connect(settings, password)
    try:
        server.send_message(message)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass
    return str(message["Message-ID"])
