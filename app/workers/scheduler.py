from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.timeutils import utcnow
from app.db.models import Job, SavedSearch
from app.db.session import SessionLocal
from app.services.activity import log_activity
from app.services.discovery.runner import reschedule_search, run_saved_search
from app.services.discovery.sources import import_job_from_url
from app.services.founder_outreach.followups import process_due_followups
from app.services.founder_outreach.sending import execute_campaign_tick

log = get_logger(__name__)

REFRESH_INTERVAL_SECONDS = 6 * 60 * 60
POLL_INTERVAL_SECONDS = 60


def _due(search: SavedSearch, now) -> bool:
    if not search.next_run_at:
        return True
    value = search.next_run_at
    if value.tzinfo is None:
        value = value.replace(tzinfo=now.tzinfo)
    return value <= now


async def run_due_searches() -> int:
    if not get_settings().enable_scheduler:
        return 0
    db = SessionLocal()
    ran = 0
    try:
        now = utcnow()
        searches = db.scalars(
            select(SavedSearch).where(
                SavedSearch.enabled.is_(True), SavedSearch.schedule_enabled.is_(True)
            )
        ).all()
        due = [search for search in searches if _due(search, now)]
        for search in due:
            jitter = random.uniform(0, min(max(0, search.jitter_minutes), 30) * 60)
            if jitter:
                await asyncio.sleep(jitter)
            try:
                result = await run_saved_search(db, search, use_ai=False)
                reschedule_search(search, success=bool(result.get("success")))
                db.commit()
                ran += 1
                log_activity(
                    db,
                    "scheduled_discovery_run",
                    f"Scheduled discovery '{search.name}' imported {result.get('imported', 0)} job(s).",
                    meta={
                        "search_id": search.id,
                        "imported": result.get("imported", 0),
                        "success": bool(result.get("success")),
                    },
                )
            except Exception as exc:  # noqa: BLE001 - keep scheduling
                log.warning("Scheduled search %s failed: %s", search.id, exc)
                reschedule_search(search, success=False)
                db.commit()
                log_activity(
                    db,
                    "scheduled_discovery_failed",
                    f"Scheduled discovery '{search.name}' failed; backing off.",
                    level="warning",
                    meta={"search_id": search.id, "error": type(exc).__name__},
                )
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduled discovery sweep failed: %s", exc)
    finally:
        db.close()
    return ran


async def refresh_stale_jobs() -> int:
    settings = get_settings()
    if not settings.enable_scheduler:
        return 0
    refreshed = 0
    db = SessionLocal()
    try:
        jobs = db.scalars(
            select(Job).where(Job.application_url.is_not(None), Job.application_url != "")
        ).all()
        for job in jobs:
            url = job.listing_url or job.application_url
            if not url.startswith(("http://", "https://")):
                continue
            try:
                data = await import_job_from_url(url)
            except Exception as exc:  # noqa: BLE001
                log.info("Scheduled refresh skipped job %s: %s", job.id, str(exc)[:120])
                continue
            if not job.description and data.get("description"):
                job.description = data["description"]
            if not job.title and data.get("title"):
                job.title = data["title"]
            if not job.company and data.get("company"):
                job.company = data["company"]
            job.last_checked = utcnow()
            refreshed += 1
        if refreshed:
            db.commit()
            log_activity(
                db,
                "jobs_refreshed",
                f"Scheduler refreshed {refreshed} job listing(s).",
                meta={"refreshed": refreshed},
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduled refresh failed: %s", exc)
    finally:
        db.close()
    return refreshed


async def run_founder_outreach_tick() -> dict:
    if not get_settings().enable_scheduler:
        return {"sent": 0, "skipped": []}
    db = SessionLocal()
    try:
        result = await execute_campaign_tick(db)
        result["followups"] = await process_due_followups(db)
        return result
    finally:
        db.close()


async def scheduler_loop(stop_event: asyncio.Event) -> None:
    last_refresh = time.monotonic()
    while not stop_event.is_set():
        try:
            await run_due_searches()
        except Exception as exc:  # noqa: BLE001
            log.warning("Scheduled discovery iteration failed: %s", exc)
        try:
            await run_founder_outreach_tick()
        except Exception as exc:  # noqa: BLE001
            log.warning("Founder outreach tick failed: %s", exc)
        if time.monotonic() - last_refresh >= REFRESH_INTERVAL_SECONDS:
            last_refresh = time.monotonic()
            try:
                await refresh_stale_jobs()
            except Exception as exc:  # noqa: BLE001
                log.warning("Scheduled job refresh failed: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
