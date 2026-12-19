from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ValidationFailure
from app.core.timeutils import iso, utcnow
from app.db.models import (
    ActivityLog,
    AppSetting,
    Application,
    CandidateProfile,
    CompanyWatchlist,
    Contact,
    Document,
    FundingSignal,
    Job,
    Outreach,
    ProviderConfig,
    SavedSearch,
)
from app.db.session import get_db
from app.domain import AI_TASKS, DEFAULT_SCORING_WEIGHTS
from app.schemas.ai import AppSettingsOut, RoutingSettings, RoutingUpdate
from app.services.activity import serialize_activity
from app.services.jobs_service import serialize_job
from app.services.profile_service import serialize_profile
from app.services.settings_service import (
    get_routing,
    get_scoring_weights,
    is_local_only,
    provider_public_dict,
    set_local_only,
    set_routing,
    set_scoring_weights,
)
from app.db.models import ProviderConfig as ProviderModel

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/health")
def health() -> dict:
    return {"ok": True, "app": "autoapply"}


@router.get("/settings", response_model=AppSettingsOut)
def read_settings(db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    routing = get_routing(db)
    weight_value = get_scoring_weights(db)
    provider_count = int(db.scalar(select(func.count(ProviderModel.id))) or 0)
    return {
        "routing": routing,
        "scoring_weights": weight_value,
        "local_only": is_local_only(db),
        "allow_remote_ai": settings.allow_remote_ai,
        "provider_count": provider_count,
    }


@router.put("/settings", response_model=AppSettingsOut)
def update_settings(payload: RoutingUpdate, db: Session = Depends(get_db)) -> dict:
    routing = payload.routing.model_dump()
    for key in ("default_provider_id", "fallback_provider_id"):
        provider_id = routing.get(key)
        if provider_id and db.get(ProviderModel, provider_id) is None:
            raise ValidationFailure(f"Provider #{provider_id} does not exist.")
    for task, provider_id in list(routing["task_providers"].items()):
        if task not in AI_TASKS:
            raise ValidationFailure(f"Unknown AI task '{task}'.")
        if provider_id and db.get(ProviderModel, provider_id) is None:
            raise ValidationFailure(f"Provider #{provider_id} does not exist.")
    set_routing(db, routing)
    if payload.scoring_weights is not None:
        set_scoring_weights(db, payload.scoring_weights)
    if payload.local_only is not None:
        set_local_only(db, payload.local_only)
    return read_settings(db)


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db)) -> dict:
    from app.ai.router import AIRouter

    ai = AIRouter(db)
    return {
        "tasks": [
            {"task": task, "provider": ai.describe(task)} for task in AI_TASKS
        ],
        "default_weights": DEFAULT_SCORING_WEIGHTS,
    }


@router.get("/logs")
def list_logs(
    limit: int = Query(100, ge=1, le=500),
    level: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(ActivityLog)
    if level:
        query = query.where(ActivityLog.level == level)
    rows = db.scalars(query.order_by(ActivityLog.id.desc()).limit(limit)).all()
    return [serialize_activity(row) for row in rows]


@router.get("/export")
def export_data(db: Session = Depends(get_db)):
    from app.services.applications.service import serialize_application
    from app.services.documents.service import serialize_document
    from app.services.discovery.funding import serialize_signal, serialize_watchlist
    from app.services.discovery.runner import serialize_search
    from app.services.outreach import contacts as contacts_service
    from app.services.outreach import sender as smtp_sender
    from app.services.outreach.service import serialize_outreach

    profile = db.scalar(select(CandidateProfile))
    payload = {
        "exported_at": iso(utcnow()),
        "profile": serialize_profile(profile) if profile else None,
        "jobs": [serialize_job(job) for job in db.scalars(select(Job)).all()],
        "documents": [serialize_document(doc) for doc in db.scalars(select(Document)).all()],
        "applications": [
            serialize_application(db, app) for app in db.scalars(select(Application)).all()
        ],
        "providers": [provider_public_dict(row) for row in db.scalars(select(ProviderConfig)).all()],
        "saved_searches": [serialize_search(row) for row in db.scalars(select(SavedSearch)).all()],
        "funding_signals": [
            serialize_signal(row) for row in db.scalars(select(FundingSignal)).all()
        ],
        "company_watchlist": [
            serialize_watchlist(row) for row in db.scalars(select(CompanyWatchlist)).all()
        ],
        "contacts": [
            contacts_service.serialize_contact(row) for row in db.scalars(select(Contact)).all()
        ],
        "outreach": [serialize_outreach(db, row) for row in db.scalars(select(Outreach)).all()],
        "smtp_settings": smtp_sender.public_settings(db),
        "settings": {
            "routing": get_routing(db),
            "scoring_weights": get_scoring_weights(db),
            "local_only": is_local_only(db),
        },
        "activity": [
            serialize_activity(row)
            for row in db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc()).limit(1000)).all()
        ],
    }
    return Response(
        content=json.dumps(payload, indent=2, default=str),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="autoapply-export.json"'},
    )


@router.delete("/data")
def delete_all_data(
    confirm: str = Query(..., description="Type DELETE to confirm"),
    include_providers: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    if confirm != "DELETE":
        raise ValidationFailure('Type "DELETE" to confirm data deletion.')
    if include_providers:
        from app.core.security import secret_store

        for provider in db.scalars(select(ProviderConfig)).all():
            secret_store.delete(provider.api_key_ref)
    for model in (
        Outreach,
        Contact,
        CompanyWatchlist,
        FundingSignal,
        SavedSearch,
        Application,
        Document,
        Job,
        CandidateProfile,
        ActivityLog,
        AppSetting,
    ):
        db.execute(delete(model))
    if include_providers:
        db.execute(delete(ProviderConfig))
    from app.core.security import secret_store as secrets

    secrets.delete("smtp-password")
    db.commit()
    return {"deleted": True, "providers_removed": include_providers}
