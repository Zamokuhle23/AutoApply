from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404
from app.core.errors import UnsafeOperation, ValidationFailure
from app.db.session import get_db
from app.schemas.application import (
    ApplicationCreate,
    ApplicationUpdate,
    SubmissionConfirmation,
)
from app.services.activity import log_activity
from app.services.applications.service import (
    ensure_application,
    get_application,
    list_applications,
    serialize_application,
    update_application,
)

router = APIRouter(prefix="/api/applications", tags=["applications"])


@router.get("")
def get_applications(status: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    return [serialize_application(db, app) for app in list_applications(db, status)]


@router.post("", status_code=201)
def create_application(payload: ApplicationCreate, db: Session = Depends(get_db)) -> dict:
    job = get_job_or_404(db, payload.job_id)
    application = ensure_application(db, job)
    if payload.document_ids:
        application = update_application(
            db,
            application,
            ApplicationUpdate(document_ids=payload.document_ids, notes=payload.notes or None),
        )
    elif payload.notes:
        application.notes = payload.notes
        db.commit()
        db.refresh(application)
    return serialize_application(db, application)


@router.get("/{application_id}")
def get_application_endpoint(application_id: int, db: Session = Depends(get_db)) -> dict:
    return serialize_application(db, get_application(db, application_id))


@router.patch("/{application_id}")
def update_application_endpoint(
    application_id: int, payload: ApplicationUpdate, db: Session = Depends(get_db)
) -> dict:
    application = update_application(db, get_application(db, application_id), payload)
    return serialize_application(db, application)


@router.post("/{application_id}/mark-submitted")
def mark_submitted(
    application_id: int, payload: SubmissionConfirmation, db: Session = Depends(get_db)
) -> dict:
    application = get_application(db, application_id)
    if not payload.confirm or payload.typed_confirmation.strip().upper() != "SUBMIT":
        raise UnsafeOperation(
            "You must confirm that you submitted the application yourself and type SUBMIT."
        )
    application = update_application(
        db,
        application,
        ApplicationUpdate(
            status="submitted",
            confirmed=True,
            note="User confirmed a manual submission.",
        ),
    )
    log_activity(
        db,
        "application_marked_submitted",
        f"User confirmed manual submission for application #{application.id}.",
        meta={"application_id": application.id, "job_id": application.job_id},
    )
    return serialize_application(db, application)


@router.delete("/{application_id}")
def delete_application(
    application_id: int, confirm: str = Query(...), db: Session = Depends(get_db)
) -> dict:
    if confirm != "DELETE":
        raise ValidationFailure('Type "DELETE" to confirm deleting this application record.')
    application = get_application(db, application_id)
    job = application.job
    db.delete(application)
    if job is not None and job.status == "application_started":
        job.status = "analyzed"
    db.commit()
    return {"deleted": True}
