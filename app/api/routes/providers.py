from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.providers import PROVIDER_KIND_LABELS, normalize_openai_base_url
from app.ai.router import AIRouter
from app.core.errors import NotFoundError, ValidationFailure
from app.core.security import secret_store
from app.db.models import ProviderConfig
from app.db.session import get_db
from app.domain import AI_TASKS, PROVIDER_KINDS
from app.schemas.ai import ProviderCreate, ProviderOut, ProviderTestResult, ProviderUpdate
from app.services.activity import log_activity
from app.services.settings_service import (
    get_routing,
    provider_public_dict,
    set_routing,
)

router = APIRouter(prefix="/api/providers", tags=["providers"])


def _get_provider(db: Session, provider_id: int) -> ProviderConfig:
    row = db.get(ProviderConfig, provider_id)
    if row is None:
        raise NotFoundError("Provider not found.")
    return row


def _validate(payload: ProviderCreate | ProviderUpdate, *, creating: bool) -> None:
    kind = getattr(payload, "kind", None)
    if kind is not None and kind not in PROVIDER_KINDS:
        raise ValidationFailure(f"Provider type must be one of: {', '.join(PROVIDER_KINDS)}.")
    base_url = getattr(payload, "base_url", None)
    if creating and kind == "openai_compatible" and not (base_url or "").strip():
        raise ValidationFailure("A base URL is required for OpenAI-compatible providers.")
    if base_url is not None and base_url and not base_url.startswith(("http://", "https://")):
        raise ValidationFailure("The base URL must start with http:// or https://.")


@router.get("")
def list_providers(db: Session = Depends(get_db)) -> list[dict]:
    return [provider_public_dict(row) for row in db.scalars(select(ProviderConfig)).all()]


@router.get("/kinds")
def list_kinds() -> dict:
    return {"kinds": PROVIDER_KIND_LABELS}


@router.get("/tasks")
def provider_tasks(db: Session = Depends(get_db)) -> dict:
    ai = AIRouter(db)
    return {
        "tasks": [{"task": task, "provider": ai.describe(task)} for task in AI_TASKS],
        "routing": get_routing(db),
    }


@router.post("", response_model=ProviderOut, status_code=201)
def create_provider(payload: ProviderCreate, db: Session = Depends(get_db)) -> dict:
    _validate(payload, creating=True)
    if db.scalar(select(ProviderConfig).where(ProviderConfig.name == payload.name.strip())):
        raise ValidationFailure("A provider with that name already exists.")
    if payload.kind == "anthropic" and not (payload.model or "").strip():
        raise ValidationFailure("Enter the Claude model ID.")
    if payload.kind == "opencode_go" and not (payload.api_key or "").strip():
        raise ValidationFailure("OpenCode Go requires an API key from the OpenCode Console.")
    if payload.kind == "opencode_go" and not (payload.model or "").strip():
        raise ValidationFailure("Enter the OpenCode Go model ID (e.g. deepseek-v4.1-flash).")
    is_local = payload.is_local or payload.kind in {"ollama", "demo"}
    base_url = normalize_openai_base_url(payload.base_url)
    if payload.kind == "opencode_go" and not base_url:
        base_url = "https://opencode.ai/inference/go/v1"
    row = ProviderConfig(
        name=payload.name.strip()[:120],
        kind=payload.kind,
        base_url=base_url,
        model=payload.model.strip(),
        is_local=is_local,
        enabled=payload.enabled,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        timeout=payload.timeout,
        context_window=payload.context_window,
        extra_headers=payload.extra_headers,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    if payload.api_key:
        ref = f"provider-{row.id}"
        secret_store.set(ref, payload.api_key)
        row.api_key_ref = ref
        db.commit()
        db.refresh(row)
    routing = get_routing(db)
    if not routing.get("default_provider_id"):
        routing["default_provider_id"] = row.id
        set_routing(db, routing)
    log_activity(
        db,
        "provider_created",
        f"Added AI provider '{row.name}' ({PROVIDER_KIND_LABELS.get(row.kind, row.kind)}).",
        meta={"provider_id": row.id, "is_local": row.is_local},
    )
    return provider_public_dict(row)


@router.put("/{provider_id}", response_model=ProviderOut)
def update_provider(
    provider_id: int, payload: ProviderUpdate, db: Session = Depends(get_db)
) -> dict:
    _validate(payload, creating=False)
    row = _get_provider(db, provider_id)
    for field in (
        "kind", "base_url", "model", "is_local", "enabled", "temperature",
        "max_tokens", "timeout", "context_window", "extra_headers",
    ):
        value = getattr(payload, field)
        if value is not None:
            if field == "base_url":
                value = normalize_openai_base_url(value)
            setattr(row, field, value)
    if payload.name is not None and payload.name.strip() != row.name:
        clash = db.scalar(
            select(ProviderConfig).where(
                ProviderConfig.name == payload.name.strip(), ProviderConfig.id != row.id
            )
        )
        if clash:
            raise ValidationFailure("A provider with that name already exists.")
        row.name = payload.name.strip()[:120]
    if payload.kind in {"ollama", "demo"}:
        row.is_local = True
    if payload.clear_api_key:
        secret_store.delete(row.api_key_ref)
        row.api_key_ref = None
    if payload.api_key:
        ref = row.api_key_ref or f"provider-{row.id}"
        secret_store.set(ref, payload.api_key)
        row.api_key_ref = ref
    db.commit()
    db.refresh(row)
    return provider_public_dict(row)


@router.post("/{provider_id}/test", response_model=ProviderTestResult)
async def test_provider(provider_id: int, db: Session = Depends(get_db)) -> dict:
    row = _get_provider(db, provider_id)
    health = await AIRouter(db).test_provider(row)
    row.last_test = {
        "ok": health.ok,
        "latency_ms": health.latency_ms,
        "message": health.message,
        **(health.extra or {}),
    }
    db.commit()
    log_activity(
        db,
        "provider_tested",
        f"Tested provider '{row.name}': {'ok' if health.ok else 'failed'}.",
        level="info" if health.ok else "warning",
        meta={"provider_id": row.id, "ok": health.ok, "latency_ms": health.latency_ms},
    )
    return {
        "ok": health.ok,
        "latency_ms": health.latency_ms,
        "message": health.message,
        "model": health.model,
    }


@router.delete("/{provider_id}")
def delete_provider(provider_id: int, db: Session = Depends(get_db)) -> dict:
    row = _get_provider(db, provider_id)
    secret_store.delete(row.api_key_ref)
    routing = get_routing(db)
    if routing.get("default_provider_id") == row.id:
        routing["default_provider_id"] = None
    if routing.get("fallback_provider_id") == row.id:
        routing["fallback_provider_id"] = None
    routing["task_providers"] = {
        task: pid for task, pid in routing.get("task_providers", {}).items() if pid != row.id
    }
    set_routing(db, routing)
    name = row.name
    db.delete(row)
    db.commit()
    log_activity(db, "provider_deleted", f"Deleted AI provider '{name}'.")
    return {"deleted": True}


@router.get("/usage/summary")
def usage_summary(db: Session = Depends(get_db)) -> dict:
    from app.db.models import ActivityLog

    total = int(db.scalar(select(func.count(ActivityLog.id))) or 0)
    fallbacks = int(
        db.scalar(
            select(func.count(ActivityLog.id)).where(ActivityLog.event == "provider_fallback")
        )
        or 0
    )
    failures = int(
        db.scalar(
            select(func.count(ActivityLog.id)).where(ActivityLog.event == "provider_error")
        )
        or 0
    )
    return {"activity_entries": total, "fallback_events": fallbacks, "provider_errors": failures}
