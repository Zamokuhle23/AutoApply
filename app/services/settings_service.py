from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import AppSetting, ProviderConfig
from app.domain import DEFAULT_SCORING_WEIGHTS

ROUTING_KEY = "routing"
WEIGHTS_KEY = "scoring_weights"
LOCAL_ONLY_KEY = "local_only"


def get_setting(db: Session, key: str, default=None):
    row = db.get(AppSetting, key)
    if row is None:
        return default
    return row.value


def set_setting(db: Session, key: str, value) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    db.commit()


def get_routing(db: Session) -> dict:
    value = get_setting(db, ROUTING_KEY, {}) or {}
    return {
        "default_provider_id": value.get("default_provider_id"),
        "fallback_provider_id": value.get("fallback_provider_id"),
        "task_providers": dict(value.get("task_providers") or {}),
    }


def set_routing(db: Session, routing: dict) -> None:
    set_setting(db, ROUTING_KEY, routing)


def get_scoring_weights(db: Session) -> dict[str, float]:
    stored = get_setting(db, WEIGHTS_KEY, {}) or {}
    weights = dict(DEFAULT_SCORING_WEIGHTS)
    for key, value in stored.items():
        if key in weights:
            try:
                weights[key] = max(0.0, float(value))
            except (TypeError, ValueError):
                continue
    total = sum(weights.values())
    if total <= 0:
        return dict(DEFAULT_SCORING_WEIGHTS)
    return {key: round(value / total, 4) for key, value in weights.items()}


def set_scoring_weights(db: Session, weights: dict[str, float]) -> dict[str, float]:
    cleaned = {}
    for key in DEFAULT_SCORING_WEIGHTS:
        try:
            cleaned[key] = max(0.0, float(weights.get(key, DEFAULT_SCORING_WEIGHTS[key])))
        except (TypeError, ValueError):
            cleaned[key] = DEFAULT_SCORING_WEIGHTS[key]
    total = sum(cleaned.values()) or 1.0
    cleaned = {key: round(value / total, 4) for key, value in cleaned.items()}
    set_setting(db, WEIGHTS_KEY, cleaned)
    return cleaned


def is_local_only(db: Session) -> bool:
    stored = get_setting(db, LOCAL_ONLY_KEY, None)
    if stored is None:
        return get_settings().local_only
    return bool(stored)


def set_local_only(db: Session, value: bool) -> None:
    set_setting(db, LOCAL_ONLY_KEY, bool(value))


def provider_public_dict(row: ProviderConfig) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "base_url": row.base_url,
        "model": row.model,
        "has_api_key": bool(row.api_key_ref),
        "is_local": bool(row.is_local),
        "enabled": bool(row.enabled),
        "temperature": row.temperature,
        "max_tokens": row.max_tokens,
        "timeout": row.timeout,
        "context_window": row.context_window,
        "extra_headers": row.extra_headers or {},
        "last_test": row.last_test or {},
    }


def first_enabled_provider(db: Session) -> ProviderConfig | None:
    return db.scalar(
        select(ProviderConfig).where(ProviderConfig.enabled.is_(True)).order_by(ProviderConfig.id)
    )
