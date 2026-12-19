from __future__ import annotations

import asyncio
import random
from datetime import timedelta
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.timeutils import iso, utcnow
from app.db.models import CompanyWatchlist, Job, SavedSearch
from app.services import textutils
from app.services.activity import log_activity
from app.services.discovery.criteria import (
    build_criteria,
    matches_criteria,
    normalize_criteria,
)
from app.services.discovery.funding import find_funding_signal, tag_job_from_funding
from app.services.discovery.google_jobs_usage import google_jobs_status
from app.services.discovery.route import resolve_job_route
from app.services.exports.csv_export import export_after_batch
from app.services.discovery.search_sources import make_client, run_source
from app.services.discovery.similarity import ProfileSimilarity
from app.services.discovery.source_settings import (
    get_web_search_settings,
    has_web_search_key,
    source_enabled,
)
from app.services.discovery.throttle import throttle
from app.services.discovery.sources import canonicalize_url, import_job_from_url, validate_http_url
from app.services.job_parser import parse_job
from app.services.jobs_service import create_job, serialize_job
from app.services.matching.service import match_job
from app.services.profile_service import get_profile, profile_data, profile_text

log = get_logger(__name__)


def serialize_search(search: SavedSearch) -> dict:
    return {
        "id": search.id,
        "name": search.name,
        "criteria": search.criteria or {},
        "sources": search.sources or [],
        "enabled": bool(search.enabled),
        "schedule_enabled": bool(search.schedule_enabled),
        "interval_hours": search.interval_hours,
        "jitter_minutes": search.jitter_minutes,
        "next_run_at": iso(search.next_run_at),
        "last_success_at": iso(search.last_success_at),
        "consecutive_failures": search.consecutive_failures,
        "source_health": search.source_health or {},
        "last_run_at": iso(search.last_run_at),
        "last_result": search.last_result or {},
        "created_at": iso(search.created_at),
        "updated_at": iso(search.updated_at),
    }


def _initial_next_run(interval_hours: int, jitter_minutes: int):
    jitter = random.uniform(0, max(0, jitter_minutes) * 60) if jitter_minutes else 0
    return utcnow() + timedelta(hours=max(1, interval_hours), seconds=jitter)


def reschedule_search(search: SavedSearch, *, success: bool) -> None:
    now = utcnow()
    if success:
        search.consecutive_failures = 0
        search.last_success_at = now
        interval = timedelta(hours=max(1, search.interval_hours or 6))
    else:
        search.consecutive_failures = int(search.consecutive_failures or 0) + 1
        backoff_hours = min(24, (search.interval_hours or 6) * (2 ** search.consecutive_failures))
        interval = timedelta(hours=backoff_hours)
    jitter = random.uniform(0, max(0, search.jitter_minutes or 0) * 60)
    search.next_run_at = now + interval + timedelta(seconds=jitter)


def create_saved_search(
    db: Session,
    *,
    name: str,
    criteria: dict,
    sources: list[str] | None = None,
    enabled: bool = True,
    schedule_enabled: bool = False,
    interval_hours: int = 6,
    jitter_minutes: int = 10,
) -> SavedSearch:
    normalized = normalize_criteria(criteria)
    search = SavedSearch(
        name=name[:160],
        criteria=normalized,
        sources=sources or normalized["sources"],
        enabled=enabled,
        schedule_enabled=schedule_enabled,
        interval_hours=max(1, min(168, int(interval_hours or 6))),
        jitter_minutes=max(0, min(120, int(jitter_minutes or 0))),
        next_run_at=_initial_next_run(interval_hours, jitter_minutes) if schedule_enabled else None,
    )
    db.add(search)
    db.commit()
    db.refresh(search)
    return search


def create_search_from_profile(
    db: Session,
    *,
    name: str,
    sources: list[str] | None = None,
    max_results: int = 40,
    include_startups: bool = True,
    schedule_enabled: bool = False,
    interval_hours: int = 6,
    jitter_minutes: int = 10,
) -> tuple[SavedSearch, list[str]]:
    row = get_profile(db)
    data = profile_data(row)
    notes: list[str] = []
    if not row.verified:
        notes.append("Profile is unverified; criteria come from unverified data. Verify before relying on matches.")
    criteria = build_criteria(
        data, sources=sources, max_results=max_results, include_startups=include_startups
    )
    if not data.preferences.target_titles:
        notes.append("No target titles set; titles were derived from recent experience/headline.")
    if not sources:
        notes.append(
            "Default sources used: Remotive, RemoteOK, Arbeitnow, We Work Remotely, Himalayas, Jobicy."
        )
    search = create_saved_search(
        db,
        name=name,
        criteria=criteria,
        sources=sources or criteria["sources"],
        schedule_enabled=schedule_enabled,
        interval_hours=interval_hours,
        jitter_minutes=jitter_minutes,
    )
    log_activity(
        db,
        "saved_search_created",
        f"Created discovery search '{search.name}' from the profile.",
        meta={"search_id": search.id, "sources": search.sources},
    )
    return search, notes


def _domain_of(url: str | None) -> str | None:
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()
    return host.replace("www.", "") or None


async def run_saved_search(
    db: Session,
    search: SavedSearch,
    *,
    use_ai: bool = False,
    client: httpx.AsyncClient | None = None,
) -> dict:
    criteria = normalize_criteria(search.criteria or {})
    sources = search.sources or criteria.get("sources") or []
    watchlist = list(db.scalars(select(CompanyWatchlist).where(CompanyWatchlist.enabled.is_(True))).all())
    owns_client = client is None
    http = client or make_client()
    raw_items: list[dict] = []
    per_source: dict[str, int] = {}
    errors: list[str] = []
    source_errors: dict[str, str] = {}
    health = dict(search.source_health or {})
    now = utcnow()
    settings = get_settings()
    throttle.reset_budget()
    active_sources: list[str] = []
    for source in sources:
        enabled, reason = source_enabled(db, source)
        if not enabled:
            per_source[source] = 0
            errors.append(f"{source}: disabled — {reason or 'disabled in source settings'}")
            health[source] = {
                "status": "disabled",
                "disabled_reason": reason or "disabled in source settings",
            }
            continue
        if source == "google_jobs":
            web = get_web_search_settings(db)
            status = google_jobs_status(
                db,
                has_key=has_web_search_key(),
                enabled=bool(web.get("enabled")),
            )
            if not status["ready"]:
                per_source[source] = 0
                errors.append(f"{source}: {status['reason']}")
                health[source] = {
                    "status": "paused" if status["exhausted"] else "not_ready",
                    "reason": status["reason"],
                    "usage": {
                        "month": status["month"],
                        "used": status["used"],
                        "limit": status["limit"],
                        "remaining": status["remaining"],
                        "resets_on": status["resets_on"],
                    },
                }
                continue
        active_sources.append(source)
    sources = active_sources
    attempted = 0
    succeeded = 0
    try:
        for index, source in enumerate(sources):
            if index:
                await asyncio.sleep(random.uniform(0, max(0.0, settings.discovery_jitter)))
            entry = dict(health.get(source) or {})
            next_attempt = entry.get("next_attempt_at")
            if next_attempt:
                try:
                    from datetime import datetime

                    parsed = datetime.fromisoformat(str(next_attempt))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=now.tzinfo)
                    if parsed > now:
                        per_source[source] = 0
                        source_errors[source] = f"backing off until {next_attempt}"
                        errors.append(f"{source}: backing off until {next_attempt}")
                        continue
                except ValueError:
                    pass
            attempted += 1
            try:
                items = await run_source(source, criteria, http, watchlist)
                per_source[source] = len(items)
                raw_items.extend(items)
                succeeded += 1
                entry.update(
                    {
                        "status": "ok",
                        "failures": 0,
                        "last_success_at": iso(now),
                        "last_error": "",
                        "next_attempt_at": None,
                    }
                )
            except AppError as exc:
                per_source[source] = 0
                source_errors[source] = exc.message
                errors.append(f"{source}: {exc.message}")
                failures = int(entry.get("failures") or 0) + 1
                backoff_hours = min(24, 6 * (2 ** failures))
                entry.update(
                    {
                        "status": "error",
                        "failures": failures,
                        "last_error": exc.message,
                        "next_attempt_at": iso(now + timedelta(hours=backoff_hours)),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - isolate a source
                per_source[source] = 0
                source_errors[source] = type(exc).__name__
                errors.append(f"{source}: {type(exc).__name__}")
                failures = int(entry.get("failures") or 0) + 1
                entry.update(
                    {
                        "status": "error",
                        "failures": failures,
                        "last_error": type(exc).__name__,
                        "next_attempt_at": iso(now + timedelta(hours=min(24, 6 * (2 ** failures)))),
                    }
                )
            health[source] = entry
    finally:
        if owns_client:
            await http.aclose()

    profile_row = get_profile(db)
    data = profile_data(profile_row)
    profile_doc = "\n".join(
        [
            profile_text(data),
            " ".join(data.preferences.target_titles),
        ]
    ).strip()
    profile_similarity = (
        ProfileSimilarity(
            profile_doc,
            [
                " ".join(
                    str(item.get(key, "")) for key in ("title", "description", "location")
                )
                for item in raw_items
            ],
        )
        if profile_doc
        else None
    )
    ranked: list[tuple[float, dict]] = []
    seen: set[str] = set()
    for item in raw_items:
        url = canonicalize_url(item.get("application_url", ""))
        key = textutils.compact_key(
            f"{item.get('company', '')}{item.get('title', '')}{item.get('location', '')}"
        )
        if (url and url in seen) or (key and key in seen):
            continue
        if url:
            seen.add(url)
        if key:
            seen.add(key)
        matched, score = matches_criteria(
            item, criteria, profile_similarity=profile_similarity
        )
        if not matched:
            continue
        if criteria.get("include_startups") is False and find_funding_signal(db, item.get("company", "")):
            continue
        ranked.append((score, item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    selected = [item for _, item in ranked[: max(5, int(criteria.get("max_results", 40)))]]

    imported = 0
    duplicates = 0
    job_ids: list[int] = []
    settings = get_settings()
    resolve_budget = settings.discovery_resolve_limit if settings.enable_route_resolution else 0
    route_client = make_client() if resolve_budget > 0 else None
    for item in selected:
        try:
            job, created = create_job(db, item)
        except AppError as exc:
            errors.append(f"{item.get('title', '')[:60]}: {exc.message}")
            continue
        if not created:
            duplicates += 1
            continue
        imported += 1
        job.saved_search_id = search.id
        job.company_domain = job.company_domain or _domain_of(job.application_url)
        tag_job_from_funding(db, job)
        db.commit()
        await parse_job(db, job, use_ai=use_ai)
        if profile_row.verified:
            await match_job(db, job, data, use_ai=False)
        if resolve_budget > 0 and job.route_resolution_status == "unresolved":
            try:
                await resolve_job_route(db, job, client=route_client)
                resolve_budget -= 1
            except Exception as exc:  # noqa: BLE001 - keep discovery resilient
                errors.append(f"route {job.id}: {type(exc).__name__}")
        job_ids.append(job.id)
    if route_client is not None:
        await route_client.aclose()

    search.last_run_at = utcnow()
    search.source_health = health
    success = succeeded > 0 or (attempted > 0 and len(source_errors) < attempted)
    search.last_result = {
        "per_source": per_source,
        "candidates": len(raw_items),
        "selected": len(selected),
        "imported": imported,
        "duplicates": duplicates,
        "errors": errors[:10],
    }
    db.commit()
    db.refresh(search)
    export_after_batch(db)
    automation_result = None
    try:
        from app.services.automation.service import run_autopilot

        automation_result = await run_autopilot(db, source="discovery")
    except Exception as exc:  # noqa: BLE001 - discovery should not fail on autopilot
        errors.append(f"autopilot: {type(exc).__name__}")
    log_activity(
        db,
        "saved_search_run",
        f"Ran discovery search '{search.name}': {imported} new job(s) from "
        f"{len(per_source)} source(s).",
        meta={
            "search_id": search.id,
            "imported": imported,
            "duplicates": duplicates,
            "errors": errors[:5],
            "per_source": per_source,
        },
    )
    return {
        "search": serialize_search(search),
        "imported": imported,
        "duplicates": duplicates,
        "candidates": len(raw_items),
        "selected": len(selected),
        "per_source": per_source,
        "errors": errors[:10],
        "job_ids": job_ids,
        "success": success,
        "sources_ok": len(per_source) - len(source_errors),
        "automation": automation_result,
    }


async def bulk_import_urls(db: Session, urls: list[str]) -> dict:
    imported = 0
    duplicates = 0
    errors: list[str] = []
    job_ids: list[int] = []
    for raw in urls[:25]:
        url = (raw or "").strip()
        if not url:
            continue
        try:
            validate_http_url(url)
            data = await import_job_from_url(url)
            job, created = create_job(db, data)
            if not created:
                duplicates += 1
                continue
            imported += 1
            await parse_job(db, job, use_ai=False)
            profile_row = get_profile(db)
            if profile_row.verified:
                await match_job(db, job, profile_data(profile_row), use_ai=False)
            if get_settings().enable_route_resolution:
                try:
                    await resolve_job_route(db, job)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"route {job.id}: {type(exc).__name__}")
            job_ids.append(job.id)
        except AppError as exc:
            errors.append(f"{url[:80]}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url[:80]}: {type(exc).__name__}")
    export_after_batch(db)
    log_activity(
        db,
        "urls_imported",
        f"Bulk import added {imported} job(s); {duplicates} duplicate(s).",
        meta={"imported": imported, "duplicates": duplicates, "errors": errors[:5]},
    )
    return {
        "imported": imported,
        "duplicates": duplicates,
        "errors": errors[:10],
        "job_ids": job_ids,
    }


def get_job_for_search(db: Session, job_id: int) -> Job | None:
    return db.get(Job, job_id)


def serialize_search_jobs(db: Session, job_ids: list[int]) -> list[dict]:
    jobs = [db.get(Job, job_id) for job_id in job_ids]
    return [serialize_job(job) for job in jobs if job is not None]
