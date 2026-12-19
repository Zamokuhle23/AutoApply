from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, UnsafeOperation, ValidationFailure
from app.core.timeutils import iso, utcnow
from app.db.models import Application, ApplicationEvent, Document, Job
from app.domain import APPLICATION_STATUSES
from app.schemas.application import ApplicationUpdate
from app.services.activity import log_activity


def ensure_application(db: Session, job: Job) -> Application:
    application = db.scalar(select(Application).where(Application.job_id == job.id))
    if application is not None:
        return application
    application = Application(
        job_id=job.id,
        status="application_started",
        application_url=job.application_url,
    )
    db.add(application)
    db.flush()
    db.add(
        ApplicationEvent(
            application_id=application.id,
            status="application_started",
            note="Application record created.",
        )
    )
    if job.status in {"discovered", "analyzed", "shortlisted"}:
        job.status = "application_started"
    db.commit()
    db.refresh(application)
    return application


def _validate_documents(db: Session, job_id: int, document_ids: list[int]) -> list[int]:
    valid: list[int] = []
    for document_id in document_ids:
        document = db.get(Document, document_id)
        if document is None:
            raise ValidationFailure(f"Document #{document_id} does not exist.")
        if document.job_id != job_id:
            raise ValidationFailure("Only documents generated for this job can be attached.")
        if document.status != "approved":
            raise UnsafeOperation(
                f"'{document.title}' is still a draft. Approve it before attaching it to an application."
            )
        valid.append(document_id)
    return valid


def update_application(db: Session, application: Application, payload: ApplicationUpdate) -> Application:
    changed_status = False
    if payload.document_ids is not None:
        application.documents = _validate_documents(db, application.job_id, payload.document_ids)
    if payload.answers is not None:
        application.answers = payload.answers
    if payload.notes is not None:
        application.notes = payload.notes
    if payload.next_action is not None:
        application.next_action = payload.next_action[:300]

    if payload.status is not None and payload.status != application.status:
        if payload.status not in APPLICATION_STATUSES:
            raise ValidationFailure(f"Unknown application status '{payload.status}'.")
        if payload.status == "submitted":
            if not payload.confirmed:
                raise UnsafeOperation(
                    "Marking an application as submitted requires explicit confirmation."
                )
            application.applied_at = application.applied_at or utcnow()
            application.submission_confirmed_at = utcnow()
            application.job.status = "submitted"
        application.status = payload.status
        application.job.status = payload.status if payload.status != "submitted" else "submitted"
        db.add(
            ApplicationEvent(
                application_id=application.id,
                status=payload.status,
                note=payload.note or "",
            )
        )
        changed_status = True

    application.updated_at = utcnow()
    db.commit()
    db.refresh(application)
    if changed_status:
        log_activity(
            db,
            "application_status_changed",
            f"Application #{application.id} set to '{application.status}'.",
            meta={"application_id": application.id, "job_id": application.job_id},
        )
    return application


def get_application(db: Session, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise NotFoundError("Application not found.")
    return application


def list_applications(db: Session, status: str | None = None) -> list[Application]:
    query = select(Application)
    if status:
        query = query.where(Application.status == status)
    return list(db.scalars(query.order_by(Application.updated_at.desc())).all())


def serialize_application(db: Session, application: Application) -> dict:
    job = application.job or db.get(Job, application.job_id)
    labels: list[str] = []
    for document_id in application.documents or []:
        document = db.get(Document, document_id)
        if document:
            labels.append(f"{document.title} (v{document.version}, {document.status})")
    return {
        "id": application.id,
        "job_id": application.job_id,
        "job_title": job.title if job else "",
        "company": job.company if job else "",
        "status": application.status,
        "application_url": application.application_url or (job.application_url if job else ""),
        "documents": application.documents or [],
        "document_labels": labels,
        "answers": application.answers or [],
        "notes": application.notes,
        "next_action": application.next_action,
        "applied_at": iso(application.applied_at),
        "submission_confirmed_at": iso(application.submission_confirmed_at),
        "created_at": iso(application.created_at),
        "updated_at": iso(application.updated_at),
        "events": [
            {
                "id": event.id,
                "status": event.status,
                "note": event.note,
                "created_at": iso(event.created_at),
            }
            for event in application.events
        ],
    }
