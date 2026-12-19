from __future__ import annotations

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404, require_verified_profile
from app.core.errors import ValidationFailure
from app.db.models import Document
from app.db.session import get_db
from app.schemas.application import SubmissionConfirmation
from app.schemas.document import DocumentContent
from app.services.applications.service import ensure_application
from app.services.browser.manager import manager
from app.services.documents.service import serialize_document

router = APIRouter(prefix="/api/browser", tags=["browser"])


class BrowserStartRequest(BaseModel):
    job_id: int
    headed: bool = True
    url: str | None = None


def _approved_documents(db: Session, job_id: int) -> list[Document]:
    return list(
        db.scalars(
            select(Document).where(Document.job_id == job_id, Document.status == "approved")
        ).all()
    )


def _approved_answers(db: Session, job_id: int) -> list[dict]:
    answers: list[dict] = []
    for document in _approved_documents(db, job_id):
        if document.kind != "answers":
            continue
        try:
            content = DocumentContent.model_validate(document.content or {})
        except Exception:
            continue
        answers.extend(
            {"question": item.question, "answer": item.answer}
            for item in content.answers
            if item.answer and not item.needs_confirmation
        )
    return answers


@router.post("/sessions")
async def start_session(payload: BrowserStartRequest, db: Session = Depends(get_db)) -> dict:
    _, data = require_verified_profile(db)
    job = get_job_or_404(db, payload.job_id)
    application = ensure_application(db, job)
    session = await manager.start(db, job=job, data=data, headed=payload.headed, url=payload.url)
    application.application_url = application.application_url or session.url
    db.commit()
    return {
        **session.summary(),
        "application_url": application.application_url,
        "documents": [serialize_document(doc) for doc in _approved_documents(db, job.id)],
        "message": (
            "Browser opened. CAPTCHA/verification fields were left untouched for you to complete."
            if session.paused_reason
            else "Browser opened and the form was scanned."
        ),
    }


@router.get("/sessions")
def list_sessions() -> list[dict]:
    return [session.summary() for session in manager.sessions.values()]


@router.get("/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    return manager.require(session_id).summary()


@router.post("/sessions/{session_id}/fill")
async def fill_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    _, data = require_verified_profile(db)
    session = manager.require(session_id)
    documents = _approved_documents(db, session.job_id)
    result = await manager.fill(
        db,
        session,
        data=data,
        documents=documents,
        answers=_approved_answers(db, session.job_id),
    )
    return {
        **result,
        "message": (
            "Known fields were filled. Review everything in the browser. "
            "CAPTCHA/verification and legal declarations are left for you."
        ),
    }


@router.post("/sessions/{session_id}/recheck")
async def recheck_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    session = manager.require(session_id)
    return await manager.recheck(db, session)


@router.post("/sessions/{session_id}/submit")
async def submit_session(
    session_id: str, payload: SubmissionConfirmation, db: Session = Depends(get_db)
) -> dict:
    session = manager.require(session_id)
    return await manager.submit(
        db, session, confirm=payload.confirm, typed_confirmation=payload.typed_confirmation
    )


@router.get("/sessions/{session_id}/screenshot")
def session_screenshot(session_id: str) -> FileResponse:
    path = manager.screenshot_path(session_id)
    return FileResponse(path, media_type="image/png", filename=path.name)


@router.post("/sessions/{session_id}/close")
async def close_session(session_id: str) -> dict:
    session = manager.require(session_id)
    await manager.close(session)
    return {"closed": True}
