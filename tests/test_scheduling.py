from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import get_settings
from app.core.errors import ProviderUnavailableError
from app.db.models import SavedSearch
from app.services.discovery.runner import (
    create_saved_search,
    reschedule_search,
    run_saved_search,
)
from app.services.discovery.throttle import DomainThrottle
from app.workers import scheduler as worker


def test_reschedule_success_and_backoff():
    search = SavedSearch(
        name="schedule test",
        criteria={},
        sources=["remotive"],
        enabled=True,
        schedule_enabled=True,
        interval_hours=6,
        jitter_minutes=10,
        consecutive_failures=0,
    )
    before = datetime.now(timezone.utc)
    reschedule_search(search, success=True)
    assert search.consecutive_failures == 0
    assert search.last_success_at is not None
    assert search.next_run_at is not None
    delta = search.next_run_at - before
    assert timedelta(hours=6) <= delta <= timedelta(hours=6, minutes=10, seconds=5)

    reschedule_search(search, success=False)
    assert search.consecutive_failures == 1
    delta = search.next_run_at - before
    assert timedelta(hours=12) <= delta <= timedelta(hours=12, minutes=10, seconds=5)

    reschedule_search(search, success=False)
    reschedule_search(search, success=False)
    assert search.consecutive_failures == 3
    # Capped at 24 hours.
    assert search.next_run_at - before <= timedelta(hours=24, minutes=10, seconds=5)


def test_domain_throttle_spacing(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "discovery_min_interval", 0.05)
    monkeypatch.setattr(settings, "discovery_jitter", 0.0)
    local = DomainThrottle()

    async def run():
        started = time.monotonic()
        await local.wait("https://throttle-test.example/one")
        await local.wait("https://throttle-test.example/two")
        return time.monotonic() - started

    elapsed = asyncio.run(run())
    assert elapsed >= 0.045

    local.note_retry_after("https://throttle-test.example/one", 2)
    assert local.blocked_for("https://throttle-test.example/one") > 0


def test_saved_search_schedule_api(client):
    created = client.post(
        "/api/discovery/searches",
        json={
            "name": "Scheduled",
            "sources": ["remotive"],
            "schedule_enabled": True,
            "interval_hours": 3,
            "jitter_minutes": 1,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["schedule_enabled"] is True
    assert body["interval_hours"] == 3
    assert body["next_run_at"] is not None

    updated = client.patch(
        f"/api/discovery/searches/{body['id']}",
        json={"interval_hours": 12, "jitter_minutes": 0},
    )
    assert updated.status_code == 200
    assert updated.json()["interval_hours"] == 12

    disabled = client.patch(
        f"/api/discovery/searches/{body['id']}", json={"schedule_enabled": False}
    )
    assert disabled.status_code == 200
    assert disabled.json()["schedule_enabled"] is False
    assert disabled.json()["next_run_at"] is None


def test_scheduler_runs_due_search(db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "enable_scheduler", True)
    search = create_saved_search(
        db,
        name="Due now",
        criteria={"titles": ["Backend Engineer"]},
        sources=["remotive"],
        schedule_enabled=True,
        interval_hours=2,
        jitter_minutes=0,
    )
    search.next_run_at = None
    db.commit()

    calls = []

    async def fake_run(db_, search_, use_ai=False):
        calls.append(search_.id)
        return {"success": True, "imported": 0, "duplicates": 0}

    monkeypatch.setattr(worker, "run_saved_search", fake_run)
    ran = asyncio.run(worker.run_due_searches())
    assert ran == 1
    assert calls == [search.id]
    db.expire_all()
    refreshed = db.get(SavedSearch, search.id)
    assert refreshed.next_run_at is not None
    assert refreshed.consecutive_failures == 0


def test_source_failure_records_health_and_backoff(db, monkeypatch):
    search = create_saved_search(
        db,
        name="Backoff source",
        criteria={"titles": ["Backend Engineer"]},
        sources=["remotive"],
    )

    async def failing_source(name, criteria, http, watchlist=None):
        raise ProviderUnavailableError("source down")

    monkeypatch.setattr("app.services.discovery.runner.run_source", failing_source)
    first = asyncio.run(run_saved_search(db, search))
    assert first["success"] is False
    health = search.source_health["remotive"]
    assert health["status"] == "error"
    assert health["failures"] == 1
    assert health["next_attempt_at"]

    second = asyncio.run(run_saved_search(db, search))
    assert second["success"] is False
    assert any("backing off" in error for error in second["errors"])


def test_disabled_source_is_skipped(client, monkeypatch):
    created = client.post(
        "/api/discovery/searches",
        json={"name": "Disabled source", "sources": ["remotive"]},
    )
    assert created.status_code == 201

    toggled = client.put(
        "/api/discovery/sources/remotive",
        json={"enabled": False, "disabled_reason": "Too noisy during testing"},
    )
    assert toggled.status_code == 200
    sources = client.get("/api/discovery/sources").json()["sources"]
    remotive = next(source for source in sources if source["key"] == "remotive")
    assert remotive["enabled"] is False
    assert "testing" in remotive["disabled_reason"]

    calls = []

    async def fake_run_source(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr("app.services.discovery.runner.run_source", fake_run_source)
    run = client.post(f"/api/discovery/searches/{created.json()['id']}/run")
    assert run.status_code == 200
    assert calls == []
    assert run.json()["imported"] == 0
    assert any("disabled" in error for error in run.json()["errors"])

    client.put("/api/discovery/sources/remotive", json={"enabled": True})


def test_per_domain_request_budget(monkeypatch):
    from app.core.errors import AppError

    settings = get_settings()
    monkeypatch.setattr(settings, "discovery_min_interval", 0.0)
    monkeypatch.setattr(settings, "discovery_jitter", 0.0)
    monkeypatch.setattr(settings, "discovery_max_requests_per_domain", 1)
    local = DomainThrottle()

    async def run():
        await local.wait("https://budget-test.example/one")
        await local.wait("https://budget-test.example/two")

    with pytest.raises(AppError):
        asyncio.run(run())
