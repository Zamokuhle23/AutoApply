from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import require_verified_profile
from app.db.session import get_db
from app.services.browser.manager import manager
from app.services.linkedin.service import (
    capture_current,
    import_captured,
    open_linkedin_session,
    search_url,
)
from app.services.profile_service import get_profile, profile_data

router = APIRouter(prefix="/api/linkedin", tags=["linkedin"])


class LinkedInSearchRequest(BaseModel):
    keywords: str | None = None


@router.get("/search-url")
def get_search_url(keywords: str | None = None, db: Session = Depends(get_db)) -> dict:
    data = profile_data(get_profile(db))
    return {
        "url": search_url(data, keywords=keywords),
        "note": (
            "Opens a remote-filtered LinkedIn search for you. Sign in manually, open a job, "
            "then capture it. AutoApply does not scrape search results or automate LinkedIn."
        ),
    }


@router.post("/sessions")
async def start_linkedin(
    payload: LinkedInSearchRequest, db: Session = Depends(get_db)
) -> dict:
    require_verified_profile(db)
    data = profile_data(get_profile(db))
    session = await open_linkedin_session(data, keywords=payload.keywords)
    return {
        **session.summary(),
        "search_url": search_url(data, keywords=payload.keywords),
        "message": (
            "LinkedIn opened. Sign in manually, filter/open a job, then click Capture current job. "
            "Only the page you explicitly capture is read."
        ),
    }


@router.post("/sessions/{session_id}/capture")
async def capture(session_id: str) -> dict:
    session = manager.require(session_id)
    return await capture_current(session)


@router.post("/sessions/{session_id}/import")
async def import_job(session_id: str, db: Session = Depends(get_db)) -> dict:
    session = manager.require(session_id)
    return await import_captured(db, session)


@router.post("/sessions/{session_id}/close")
async def close(session_id: str) -> dict:
    session = manager.require(session_id)
    await manager.close(session)
    return {"closed": True}
