from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_verified_profile
from app.core.errors import NotFoundError, ValidationFailure
from app.db.models import SavedSearch
from app.db.session import get_db
from app.schemas.discovery import (
    BulkUrlImportRequest,
    FromProfileRequest,
    SavedSearchCreate,
    SavedSearchUpdate,
)
from app.services.discovery.criteria import (
    ALL_SOURCES,
    build_criteria,
    normalize_criteria,
    search_links,
)
from app.services.discovery.google_jobs_usage import get_google_jobs_usage
from app.services.discovery.search_sources import SOURCE_META
from app.services.discovery.source_settings import (
    get_source_settings,
    get_web_search_settings,
    has_web_search_key,
    save_web_search_settings,
    update_source_setting,
)
from app.services.discovery.runner import (
    bulk_import_urls,
    create_saved_search,
    create_search_from_profile,
    run_saved_search,
    serialize_search,
)
from app.services.profile_service import get_profile, profile_data

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


def _get_search(db: Session, search_id: int) -> SavedSearch:
    row = db.get(SavedSearch, search_id)
    if row is None:
        raise NotFoundError("Saved search not found.")
    return row


class SourceToggle(BaseModel):
    enabled: bool
    disabled_reason: str = ""


class WebSearchSettings(BaseModel):
    enabled: bool = False
    api_key: str | None = None
    clear_key: bool = False
    gl: str = "us"
    hl: str = "en"


@router.get("/sources")
def sources(db: Session = Depends(get_db)) -> dict:
    stored = get_source_settings(db)
    return {
        "sources": [
            {
                "key": key,
                **(SOURCE_META.get(key) or {"label": key, "kind": "unknown", "note": ""}),
                "enabled": bool((stored.get(key) or {}).get("enabled", True)),
                "disabled_reason": (stored.get(key) or {}).get("disabled_reason", ""),
            }
            for key in ALL_SOURCES
        ],
        "link_only": [
            "LinkedIn Jobs",
            "Wellfound",
            "Indeed",
            "Welcome to the Jungle",
            "Google Jobs (optional SerpAPI key; 250 free searches/month include automated Google Jobs)",
        ],
        "note": (
            "Feeds and public ATS APIs are imported automatically. LinkedIn and similar sites are "
            "opened as user-driven searches; they are not scraped. Random delays are not permission "
            "to automate a prohibited source."
        ),
    }


@router.put("/sources/{source}")
def toggle_source(source: str, payload: SourceToggle, db: Session = Depends(get_db)) -> dict:
    if source not in ALL_SOURCES:
        raise ValidationFailure(f"Unknown source '{source}'.")
    update_source_setting(
        db, source, enabled=payload.enabled, disabled_reason=payload.disabled_reason
    )
    return {"source": source, "enabled": payload.enabled}


@router.get("/web-search")
def read_web_search(db: Session = Depends(get_db)) -> dict:
    usage = get_google_jobs_usage(db)
    return {
        **get_web_search_settings(db),
        "has_key": has_web_search_key(),
        "usage": usage,
        "note": (
            "Optional SerpAPI Google Jobs API. No Google result pages are scraped. "
            "The free plan allows 250 searches per month; the source pauses automatically "
            "until the next month when that limit is reached."
        ),
    }


@router.put("/web-search")
def update_web_search(payload: WebSearchSettings, db: Session = Depends(get_db)) -> dict:
    save_web_search_settings(
        db,
        enabled=payload.enabled,
        api_key=payload.api_key,
        clear_key=payload.clear_key,
        gl=payload.gl,
        hl=payload.hl,
    )
    return read_web_search(db)


@router.get("/criteria")
def criteria_preview(db: Session = Depends(get_db)) -> dict:
    row = get_profile(db)
    data = profile_data(row)
    criteria = build_criteria(data)
    notes = []
    if not row.verified:
        notes.append("Profile is not verified. Verify it before trusting the derived criteria.")
    if not data.preferences.target_titles:
        notes.append("No target titles set; titles were derived from experience/headline.")
    return {"criteria": criteria, "profile_verified": bool(row.verified), "notes": notes}


@router.get("/search-links")
def links(search_id: int | None = None, db: Session = Depends(get_db)) -> list[dict]:
    if search_id:
        criteria = normalize_criteria(_get_search(db, search_id).criteria)
    else:
        criteria = build_criteria(profile_data(get_profile(db)))
    return search_links(criteria)


@router.get("/searches")
def list_searches(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(SavedSearch).order_by(SavedSearch.id.desc())).all()
    return [serialize_search(row) for row in rows]


@router.post("/searches", status_code=201)
def create_search(payload: SavedSearchCreate, db: Session = Depends(get_db)) -> dict:
    criteria = payload.criteria or build_criteria(profile_data(get_profile(db)))
    sources = payload.sources or normalize_criteria(criteria)["sources"]
    unknown = [source for source in sources if source not in ALL_SOURCES]
    if unknown:
        raise ValidationFailure(f"Unknown sources: {', '.join(unknown)}")
    if db.scalar(select(SavedSearch).where(SavedSearch.name == payload.name.strip())):
        raise ValidationFailure("A saved search with that name already exists.")
    search = create_saved_search(
        db,
        name=payload.name.strip() or "Discovery search",
        criteria=criteria,
        sources=sources,
        enabled=payload.enabled,
        schedule_enabled=payload.schedule_enabled,
        interval_hours=payload.interval_hours,
        jitter_minutes=payload.jitter_minutes,
    )
    return serialize_search(search)


@router.post("/searches/from-profile", status_code=201)
def create_from_profile(payload: FromProfileRequest, db: Session = Depends(get_db)) -> dict:
    require_verified_profile(db)
    try:
        search, notes = create_search_from_profile(
            db,
            name=payload.name.strip() or "Resume-based search",
            sources=payload.sources,
            max_results=payload.max_results,
            include_startups=payload.include_startups,
            schedule_enabled=payload.schedule_enabled,
            interval_hours=payload.interval_hours,
            jitter_minutes=payload.jitter_minutes,
        )
    except IntegrityError as exc:
        db.rollback()
        raise ValidationFailure("A saved search with that name already exists.") from exc
    result = serialize_search(search)
    result["notes"] = notes
    return result


@router.patch("/searches/{search_id}")
def update_search(search_id: int, payload: SavedSearchUpdate, db: Session = Depends(get_db)) -> dict:
    search = _get_search(db, search_id)
    if payload.name is not None:
        search.name = payload.name.strip()[:160] or search.name
    if payload.criteria is not None:
        normalized = normalize_criteria(payload.criteria)
        search.criteria = normalized
        candidate_sources = normalized.get("sources") or []
        if candidate_sources and all(source in ALL_SOURCES for source in candidate_sources):
            search.sources = candidate_sources
    if payload.sources is not None:
        unknown = [source for source in payload.sources if source not in ALL_SOURCES]
        if unknown:
            raise ValidationFailure(f"Unknown sources: {', '.join(unknown)}")
        search.sources = payload.sources
    if payload.enabled is not None:
        search.enabled = payload.enabled
    if payload.interval_hours is not None:
        search.interval_hours = payload.interval_hours
    if payload.jitter_minutes is not None:
        search.jitter_minutes = payload.jitter_minutes
    if payload.schedule_enabled is not None:
        search.schedule_enabled = payload.schedule_enabled
        if payload.schedule_enabled:
            from app.services.discovery.runner import reschedule_search

            reschedule_search(search, success=True)
        else:
            search.next_run_at = None
    db.commit();
    db.refresh(search)
    return serialize_search(search)


@router.delete("/searches/{search_id}")
def delete_search(search_id: int, db: Session = Depends(get_db)) -> dict:
    search = _get_search(db, search_id)
    db.delete(search)
    db.commit()
    return {"deleted": True}


@router.post("/searches/{search_id}/run")
async def run_search(
    search_id: int,
    use_ai: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    search = _get_search(db, search_id)
    return await run_saved_search(db, search, use_ai=use_ai)


@router.post("/import-urls")
async def import_urls(payload: BulkUrlImportRequest, db: Session = Depends(get_db)) -> dict:
    return await bulk_import_urls(db, payload.urls)


@router.post("/resolve-routes")
async def resolve_routes(limit: int = Query(10, ge=1, le=50), db: Session = Depends(get_db)) -> dict:
    from app.services.discovery.route import resolve_pending_routes

    return await resolve_pending_routes(db, limit=limit)
