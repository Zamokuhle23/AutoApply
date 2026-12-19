from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.router import AIRouter
from app.db.models import Job
from app.db.session import get_db
from app.schemas.application import DashboardOut
from app.services.activity import serialize_activity
from app.services.jobs_service import dashboard_counts, serialize_job
from app.db.models import ActivityLog
from app.services.profile_service import get_profile, profile_data, serialize_profile
from app.services.settings_service import get_routing

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
def dashboard(db: Session = Depends(get_db)) -> dict:
    counts = dashboard_counts(db)
    activity = [
        serialize_activity(entry)
        for entry in db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc()).limit(12)).all()
    ]
    ai = AIRouter(db)
    default_row = ai.provider_row("job_extraction")
    provider_status = {
        "configured": default_row is not None,
        "name": default_row.name if default_row else None,
        "model": default_row.model if default_row else None,
        "is_local": default_row.is_local if default_row else None,
        "last_test": (default_row.last_test or {}) if default_row else {},
        "routing": get_routing(db),
    }
    profile = get_profile(db)
    data = profile_data(profile)
    top = db.scalars(
        select(Job)
        .where(Job.fit_score.is_not(None))
        .order_by(Job.fit_score.desc(), Job.id.desc())
        .limit(5)
    ).all()
    return {
        "counts": counts,
        "recent_activity": activity,
        "provider_status": provider_status,
        "profile_ready": bool(profile.verified and data.full_name),
        "profile_completeness": serialize_profile(profile)["completeness"],
        "top_matches": [
            {
                "id": job.id,
                "title": job.title,
                "company": job.company,
                "fit_score": job.fit_score,
                "recommendation": (job.fit or {}).get("recommendation"),
                "status": job.status,
            }
            for job in top
        ],
    }
