from __future__ import annotations

import asyncio

import httpx
import pytest

from app.core.errors import AppError
from app.core.security import secret_store
from app.db.models import AppSetting
from app.services.discovery import search_sources
from app.services.discovery.google_jobs_usage import (
    KEY,
    get_google_jobs_usage,
    google_jobs_status,
    release_google_jobs_search,
    reserve_google_jobs_search,
)
from app.services.discovery.search_sources import fetch_google_jobs
from app.services.discovery.source_settings import (
    SERPAPI_SECRET_REF,
    save_web_search_settings,
)


def exhausted_usage(db) -> dict:
    usage = get_google_jobs_usage(db)
    row = db.get(AppSetting, KEY)
    value = {
        **usage,
        "used": usage["limit"],
        "last_reserved_at": "",
        "last_success_at": "",
        "last_query": "",
    }
    if row is None:
        db.add(AppSetting(key=KEY, value=value))
    else:
        row.value = value
    db.commit()
    return get_google_jobs_usage(db)


def test_google_jobs_free_quota_reserves_and_releases(db):
    usage = get_google_jobs_usage(db)
    row = db.get(AppSetting, KEY)
    value = {**usage, "used": usage["limit"] - 1}
    if row is None:
        db.add(AppSetting(key=KEY, value=value))
    else:
        row.value = value
    db.commit()

    reserved = reserve_google_jobs_search(db)
    assert reserved is not None
    assert reserved["used"] == usage["limit"]
    assert reserved["remaining"] == 0
    assert reserve_google_jobs_search(db) is None

    released = release_google_jobs_search(db)
    assert released["used"] == usage["limit"] - 1
    assert reserve_google_jobs_search(db) is not None


def test_google_jobs_status_requires_key_and_reports_exhaustion(db):
    save_web_search_settings(db, enabled=True)
    no_key = google_jobs_status(db, has_key=False, enabled=True)
    assert no_key["ready"] is False
    assert "key" in no_key["reason"].lower()

    exhausted_usage(db)
    secret_store.set(SERPAPI_SECRET_REF, "test-key")
    exhausted = google_jobs_status(db, has_key=True, enabled=True)
    assert exhausted["ready"] is False
    assert exhausted["exhausted"] is True
    assert "limit reached" in exhausted["reason"].lower()


def test_google_jobs_does_not_call_api_after_free_limit(db, monkeypatch):
    secret_store.set(SERPAPI_SECRET_REF, "test-key")
    save_web_search_settings(db, enabled=True)
    exhausted_usage(db)

    calls: list[str] = []

    async def fake_get(*args, **kwargs):
        calls.append("called")
        raise AssertionError("SerpAPI must not be called after the free limit")

    monkeypatch.setattr(search_sources, "_get", fake_get)
    with pytest.raises(AppError, match="limit reached"):
        asyncio.run(
            fetch_google_jobs(
                {"titles": ["Python Engineer"], "skills": ["Python"]},
                httpx.AsyncClient(),
            )
        )
    assert calls == []


def test_google_jobs_counts_one_successful_search(db, monkeypatch):
    secret_store.set(SERPAPI_SECRET_REF, "test-key")
    save_web_search_settings(db, enabled=True)

    calls: list[str] = []

    class FakeResponse:
        def json(self):
            return {"jobs_results": []}

    async def fake_get(*args, **kwargs):
        calls.append("called")
        return FakeResponse()

    monkeypatch.setattr(search_sources, "_get", fake_get)
    jobs = asyncio.run(
        fetch_google_jobs(
            {"titles": ["Python Engineer"], "skills": ["Python"]},
            httpx.AsyncClient(),
        )
    )
    assert jobs == []
    assert calls == ["called"]
    usage = get_google_jobs_usage(db)
    assert usage["used"] == 1
    assert usage["remaining"] == usage["limit"] - 1


def test_cross_source_repeat_with_location_variant_is_deduped(db):
    from app.services.jobs_service import create_job

    first, created = create_job(
        db,
        {
            "title": "Python Engineer",
            "company": "Canonical",
            "location": "Worldwide",
            "description": "Python remote worldwide.",
            "application_url": "https://jobicy.com/jobs/1",
            "source": "jobicy",
            "source_job_id": "1",
        },
    )
    assert created is True
    second, created = create_job(
        db,
        {
            "title": "Python Engineer",
            "company": "Canonical",
            "location": "Home based - Worldwide",
            "description": "Python remote worldwide.",
            "application_url": "https://job-boards.greenhouse.io/canonical/jobs/2",
            "source": "greenhouse:canonical",
            "source_job_id": "2",
        },
    )
    assert created is False
    assert second.id == first.id
