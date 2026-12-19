from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ValidationFailure
from app.db.models import CompanyWatchlist, FundingSignal
from app.db.session import get_db
from app.schemas.discovery import WatchlistCreate
from app.services.activity import log_activity
from app.services.discovery.funding import (
    add_to_watchlist,
    recent_signals,
    refresh_funding,
    serialize_signal,
    serialize_watchlist,
    watch_and_import,
)
from app.services.discovery.search_sources import ATS_TYPES

router = APIRouter(prefix="/api/startups", tags=["startups"])


class FundingRefreshRequest(BaseModel):
    days: int = 30


def _get_signal(db: Session, signal_id: int) -> FundingSignal:
    row = db.get(FundingSignal, signal_id)
    if row is None:
        raise NotFoundError("Funding signal not found.")
    return row


@router.get("")
def list_startups(
    days: int = Query(45, ge=1, le=365),
    round: str = "",
    db: Session = Depends(get_db),
) -> list[dict]:
    return [serialize_signal(row) for row in recent_signals(db, days=days, round_filter=round)]


@router.post("/refresh")
async def refresh(payload: FundingRefreshRequest, db: Session = Depends(get_db)) -> dict:
    result = await refresh_funding(db, days=payload.days)
    return {
        "found": result["found"],
        "new": result["new"],
        "errors": result["errors"],
        "message": (
            f"Scanned public funding news: {result['found']} signal(s) seen, {result['new']} new."
            + (" Some sources were unavailable." if result["errors"] else "")
        ),
    }


@router.get("/watchlist")
def watchlist(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(CompanyWatchlist).order_by(CompanyWatchlist.id.desc())).all()
    return [serialize_watchlist(row) for row in rows]


@router.post("/watchlist", status_code=201)
def add_watchlist(payload: WatchlistCreate, db: Session = Depends(get_db)) -> dict:
    if payload.ats_type and payload.ats_type not in ATS_TYPES:
        raise ValidationFailure(f"ATS type must be one of: {', '.join(ATS_TYPES)}.")
    if payload.ats_type and not payload.ats_slug:
        raise ValidationFailure("Provide the ATS company slug.")
    row = add_to_watchlist(
        db,
        payload.company,
        ats_type=payload.ats_type,
        ats_slug=payload.ats_slug,
        domain=payload.domain,
        notes=payload.notes,
    )
    log_activity(
        db,
        "watchlist_updated",
        f"Watching company '{row.company}' for new roles.",
        meta={"watchlist_id": row.id, "ats_type": row.ats_type},
    )
    return serialize_watchlist(row)


@router.delete("/watchlist/{watchlist_id}")
def delete_watchlist(watchlist_id: int, db: Session = Depends(get_db)) -> dict:
    row = db.get(CompanyWatchlist, watchlist_id)
    if row is None:
        raise NotFoundError("Watchlist entry not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.post("/{signal_id}/import")
async def import_startup_jobs(signal_id: int, db: Session = Depends(get_db)) -> dict:
    signal = _get_signal(db, signal_id)
    result = await watch_and_import(db, signal)
    return result
