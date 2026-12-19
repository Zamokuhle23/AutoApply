from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import AppSetting

KEY = "discovery_source_settings"
WEB_SEARCH_KEY = "web_search_settings"
SERPAPI_SECRET_REF = "serpapi-key"


def get_source_settings(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    return dict(row.value or {}) if row else {}


def update_source_setting(
    db: Session, source: str, *, enabled: bool, disabled_reason: str = ""
) -> dict:
    value = get_source_settings(db)
    value[source] = {
        "enabled": bool(enabled),
        "disabled_reason": (disabled_reason or "")[:300],
    }
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=value))
    else:
        row.value = value
    db.commit()
    return value


def source_enabled(db: Session, source: str) -> tuple[bool, str]:
    entry = get_source_settings(db).get(source) or {}
    return bool(entry.get("enabled", True)), entry.get("disabled_reason", "")


def get_web_search_settings(db: Session) -> dict:
    row = db.get(AppSetting, WEB_SEARCH_KEY)
    value = {"provider": "serpapi", "enabled": False, "gl": "us", "hl": "en"}
    if row and isinstance(row.value, dict):
        value.update(row.value)
    return value


def save_web_search_settings(
    db: Session,
    *,
    enabled: bool,
    api_key: str | None = None,
    clear_key: bool = False,
    gl: str = "us",
    hl: str = "en",
) -> dict:
    from app.core.security import secret_store

    value = {
        "provider": "serpapi",
        "enabled": bool(enabled),
        "gl": (gl or "us")[:8],
        "hl": (hl or "en")[:8],
    }
    row = db.get(AppSetting, WEB_SEARCH_KEY)
    if row is None:
        db.add(AppSetting(key=WEB_SEARCH_KEY, value=value))
    else:
        row.value = value
    if clear_key:
        secret_store.delete(SERPAPI_SECRET_REF)
    if api_key:
        secret_store.set(SERPAPI_SECRET_REF, api_key)
    db.commit()
    return value


def has_web_search_key() -> bool:
    from app.core.security import secret_store

    return bool(secret_store.get(SERPAPI_SECRET_REF))
