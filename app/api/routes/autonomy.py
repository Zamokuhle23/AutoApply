from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.autonomy.service import (
    autonomy_status,
    captcha_queue,
    resume_after_captcha,
    run_autonomy,
    save_autonomy_settings,
)

router = APIRouter(prefix="/api/autonomy", tags=["autonomy"])


class AutonomyUpdate(BaseModel):
    auto_fill_applications: bool | None = None
    auto_attach_approved_documents: bool | None = None
    auto_submit_applications: bool | None = None
    auto_accept_legal_declarations: bool | None = None
    stop_on_captcha: bool | None = None
    require_review_for_unknown_fields: bool | None = None


@router.get("")
def read_autonomy(db: Session = Depends(get_db)) -> dict:
    return autonomy_status(db)


@router.put("")
def update_autonomy(payload: AutonomyUpdate, db: Session = Depends(get_db)) -> dict:
    save_autonomy_settings(db, payload.model_dump(exclude_unset=True))
    return autonomy_status(db)


@router.get("/queue")
def read_captcha_queue(db: Session = Depends(get_db)) -> list[dict]:
    return captcha_queue(db)


@router.post("/resume/{session_id}")
async def resume_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    return await resume_after_captcha(db, session_id)


@router.post("/run")
async def run_now(
    limit: int = Query(1, ge=1, le=10),
    headed: bool = Query(True),
    job_id: int | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    return await run_autonomy(db, limit=limit, headed=headed, job_id=job_id)
