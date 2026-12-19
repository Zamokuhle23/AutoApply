from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_verified_profile
from app.db.session import get_db
from app.services.automation.service import (
    automation_status,
    run_autopilot,
    save_automation_settings,
)

router = APIRouter(prefix="/api/automation", tags=["automation"])


class AutomationUpdate(BaseModel):
    enabled: bool | None = None
    auto_shortlist: bool | None = None
    auto_generate_documents: bool | None = None
    auto_approve_clean_documents: bool | None = None
    min_fit: int | None = Field(None, ge=0, le=100)
    allowed_eligibility: list[str] | None = None
    exclude_title_terms: list[str] | None = None
    docs_per_batch: int | None = Field(None, ge=1, le=10)
    doc_kinds: list[str] | None = None
    keep_discovery_running: bool | None = None
    interval_hours: int | None = Field(None, ge=1, le=168)
    jitter_minutes: int | None = Field(None, ge=0, le=120)


@router.get("")
def read_automation(db: Session = Depends(get_db)) -> dict:
    return automation_status(db)


@router.put("")
def update_automation(payload: AutomationUpdate, db: Session = Depends(get_db)) -> dict:
    save_automation_settings(db, payload.model_dump(exclude_unset=True))
    return automation_status(db)


@router.post("/run")
async def run_now(
    doc_limit: int = Query(3, ge=1, le=10), db: Session = Depends(get_db)
) -> dict:
    require_verified_profile(db)
    return await run_autopilot(db, source="manual", doc_limit=doc_limit)
