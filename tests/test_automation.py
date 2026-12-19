from __future__ import annotations

from tests.conftest import DESCRIPTION, create_job, create_profile


def _analyze(client, job_id: int) -> dict:
    response = client.post(f"/api/jobs/{job_id}/analyze?use_ai=false")
    assert response.status_code == 200, response.text
    return response.json()


def test_autopilot_shortlists_relevant_and_prepares_drafts(client):
    create_profile(client)
    relevant = create_job(
        client,
        title="Senior Python Backend Engineer",
        company="Acme",
        work_mode="remote",
        application_url="https://example.com/jobs/relevant",
    )
    animator = create_job(
        client,
        title="Animator Intern",
        company="Bybit",
        work_mode="remote",
        application_url="https://example.com/jobs/animator",
    )
    restricted = create_job(
        client,
        title="Python Backend Engineer",
        company="Brazil Co",
        location="Remote - Brazil",
        work_mode="remote",
        application_url="https://example.com/jobs/brazil",
        description="You must be located in Brazil. Python FastAPI PostgreSQL.",
    )
    for job in (relevant, animator, restricted):
        _analyze(client, job["id"])

    settings = client.put(
        "/api/automation",
        json={
            "enabled": True,
            "auto_shortlist": True,
            "auto_generate_documents": True,
            "min_fit": 40,
            "docs_per_batch": 2,
            "allowed_eligibility": ["worldwide", "regional", "unknown"],
            "keep_discovery_running": False,
        },
    )
    assert settings.status_code == 200, settings.text

    run = client.post("/api/automation/run?doc_limit=2")
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["enabled"] is True
    assert result["shortlisted"] >= 1
    assert result["documents_generated"] >= 1

    statuses = {
        job["id"]: client.get(f"/api/jobs/{job['id']}").json()["status"]
        for job in (relevant, animator, restricted)
    }
    assert statuses[relevant["id"]] == "shortlisted"
    assert statuses[animator["id"]] != "shortlisted"
    assert statuses[restricted["id"]] != "shortlisted"

    documents = client.get(f"/api/documents?job_id={relevant['id']}").json()
    assert documents
    assert all(doc["status"] == "draft" for doc in documents)
    assert not any(doc["status"] == "approved" for doc in documents)
    assert client.get(f"/api/documents?job_id={animator['id']}").json() == []

    status = client.get("/api/automation").json()
    assert status["shortlisted_jobs"] == 1
    assert status["draft_documents"] >= 1


def test_autopilot_disabled_is_noop(client):
    create_profile(client)
    job = create_job(client)
    _analyze(client, job["id"])
    run = client.post("/api/automation/run")
    assert run.status_code == 200
    assert run.json()["enabled"] is False
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "analyzed"


def test_autopilot_requires_verified_profile(client):
    create_profile(client, verified=False)
    response = client.post("/api/automation/run")
    assert response.status_code == 422


def test_autopilot_can_schedule_searches(client):
    create_profile(client)
    search = client.post(
        "/api/discovery/searches",
        json={"name": "Autopilot schedule", "sources": ["remotive"]},
    ).json()
    assert search["schedule_enabled"] is False

    saved = client.put(
        "/api/automation",
        json={
            "enabled": True,
            "keep_discovery_running": True,
            "interval_hours": 4,
            "jitter_minutes": 5,
        },
    )
    assert saved.status_code == 200, saved.text

    refreshed = client.get("/api/discovery/searches").json()
    updated = next(item for item in refreshed if item["id"] == search["id"])
    assert updated["schedule_enabled"] is True
    assert updated["interval_hours"] == 4
    assert updated["next_run_at"] is not None


def test_autopilot_document_limit(client):
    create_profile(client)
    first = create_job(
        client,
        title="Python Backend Engineer",
        company="One",
        work_mode="remote",
        application_url="https://example.com/jobs/one",
    )
    second = create_job(
        client,
        title="Backend Python Engineer",
        company="Two",
        work_mode="remote",
        application_url="https://example.com/jobs/two",
    )
    for job in (first, second):
        _analyze(client, job["id"])
    client.put(
        "/api/automation",
        json={
            "enabled": True,
            "min_fit": 30,
            "auto_generate_documents": True,
            "docs_per_batch": 1,
            "keep_discovery_running": False,
        },
    )
    run = client.post("/api/automation/run?doc_limit=1").json()
    assert run["documents_generated"] <= 3
    jobs_with_docs = [
        job["id"]
        for job in (first, second)
        if client.get(f"/api/documents?job_id={job['id']}").json()
    ]
    assert len(jobs_with_docs) == 1
