from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ValidationFailure
from app.db.models import Job
from app.services.profile_service import get_profile, profile_data


def get_job_or_404(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job not found.")
    return job


def require_verified_profile(db: Session):
    row = get_profile(db)
    if not row.verified:
        raise ValidationFailure(
            "Verify your candidate profile first. AI matching, document generation and "
            "browser assistance only use verified facts."
        )
    data = profile_data(row)
    if not (data.full_name or data.email or data.skills or data.experience):
        raise ValidationFailure("Your profile is empty. Add your details before continuing.")
    return row, data
