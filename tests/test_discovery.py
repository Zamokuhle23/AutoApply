from __future__ import annotations

import asyncio

import httpx
import pytest

from app.db.models import FundingSignal
from app.schemas.profile import ProfileData
from app.services.discovery.criteria import build_criteria, matches_criteria, search_links, title_relevance
from app.services.discovery.similarity import ProfileSimilarity
from app.services.profile_service import profile_text
from app.services.discovery.search_sources import (
    fetch_greenhouse,
    fetch_remoteok,
    fetch_himalayas,
    fetch_jobicy,
    fetch_recruitee,
    fetch_remotive,
    fetch_workable,
    fetch_weworkremotely,
)
from tests.conftest import create_job, create_profile, profile_payload


def source_item(
    *,
    title: str = "Backend Engineer",
    company: str = "Acme Robotics",
    description: str = "Python FastAPI PostgreSQL remote role in EMEA",
    url: str = "https://jobs.example.com/1",
    source: str = "remotive",
    job_id: str = "1",
    location: str = "Remote (EMEA)",
    work_mode: str = "remote",
) -> dict:
    return {
        "title": title,
        "company": company,
        "location": location,
        "work_mode": work_mode,
        "employment_type": "Full-time",
        "salary_min": None,
        "salary_max": None,
        "currency": "",
        "description": description,
        "application_url": url,
        "source": source,
        "source_job_id": job_id,
        "posted_date": None,
        "raw": {},
    }


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_criteria_from_profile_and_links(client, db):
    create_profile(client)
    preview = client.get("/api/discovery/criteria").json()
    assert preview["profile_verified"] is True
    criteria = preview["criteria"]
    assert "Backend Engineer" in criteria["titles"]
    assert "Python" in criteria["skills"]
    assert criteria["remote_only"] is True
    assert "remotive" in criteria["sources"]
    assert "EMEA" in criteria["regions"]
    assert "Europe" not in criteria["regions"]
    assert criteria["min_profile_similarity"] > 0

    links = client.get("/api/discovery/search-links").json()
    urls = " ".join(link["url"] for link in links)
    assert "linkedin.com/jobs" in urls
    assert "wellfound.com" in urls
    assert all(link["note"] for link in links)


def test_matching_filters_onsite_and_keeps_remote():
    data = ProfileData.model_validate(profile_payload())
    criteria = build_criteria(data)
    remote = source_item()
    assert matches_criteria(remote, criteria)[0] is True
    onsite = source_item(
        description="Python backend engineer, work from our Berlin office",
        location="Berlin, Germany",
        work_mode="on-site",
    )
    assert matches_criteria(onsite, criteria)[0] is False
    chef = source_item(title="Head Chef", description="Kitchen leadership", work_mode="remote")
    assert matches_criteria(chef, criteria)[0] is False


def test_profile_similarity_drives_matching_without_title_keywords():
    data = ProfileData.model_validate(profile_payload())
    criteria = build_criteria(data)
    relevant = source_item(
        title="Software Engineer, Applied Intelligence",
        description=(
            "Build Python FastAPI services and machine learning workflows. "
            "Own PostgreSQL data models and deploy with Docker and Kubernetes."
        ),
    )
    unrelated = source_item(
        title="Head Chef",
        description="Lead kitchen operations, menu design and food safety.",
    )
    assert title_relevance(relevant["title"]) == 0
    model = ProfileSimilarity(
        profile_text(data) + " " + " ".join(data.preferences.target_titles),
        [relevant["description"], unrelated["description"]],
    )
    relevant_score = model.score_item(relevant)
    unrelated_score = model.score_item(unrelated)
    assert relevant_score > unrelated_score

    criteria["min_profile_similarity"] = max(0.0, relevant_score - 0.001)
    assert matches_criteria(relevant, criteria, profile_similarity=model)[0] is True
    assert matches_criteria(unrelated, criteria, profile_similarity=model)[0] is False


def test_ats_jobs_are_not_dropped_by_posted_age():
    data = ProfileData.model_validate(profile_payload())
    criteria = build_criteria(data)
    criteria["posted_within_days"] = 30
    old_ats = source_item(source="greenhouse:canonical")
    old_ats["posted_date"] = "2024-01-01T00:00:00Z"
    assert matches_criteria(old_ats, criteria)[0] is True
    old_board = source_item(source="remotive")
    old_board["posted_date"] = "2024-01-01T00:00:00Z"
    assert matches_criteria(old_board, criteria)[0] is False


def test_title_boundaries_do_not_treat_engineering_manager_as_engineer():
    assert title_relevance("Python Engineer") > 0
    assert title_relevance("Python Engineering Manager, Commercial Systems") == 0


def test_search_links_are_user_driven():
    data = ProfileData.model_validate(profile_payload())
    links = search_links(build_criteria(data))
    names = {link["name"] for link in links}
    assert any("LinkedIn" in name for name in names)
    assert any("Wellfound" in name for name in names)
    assert all("does not scrape" in link["note"] for link in links)


def test_create_search_from_profile_and_run(client, monkeypatch, db):
    create_profile(client)
    db.add(
        FundingSignal(
            company="Acme Robotics",
            round="seed",
            amount="$8M",
            announced_date="2026-01-15",
            source="techcrunch",
            url="https://news.example.com/acme",
            summary="Acme Robotics raises $8M seed",
        )
    )
    db.commit()

    created = client.post(
        "/api/discovery/searches/from-profile",
        json={"name": "Remote backend", "sources": ["remotive"], "max_results": 5},
    )
    assert created.status_code == 201, created.text
    search = created.json()
    assert search["criteria"]["titles"]
    assert search["sources"] == ["remotive"]

    calls = []

    async def fake_run_source(name, criteria, client_, watchlist=None):
        calls.append(name)
        return [
            source_item(url="https://jobs.example.com/backend-1"),
            source_item(
                title="Backend Engineer",
                company="Other Co",
                description="Python remote role",
                url="https://jobs.example.com/backend-2",
                job_id="2",
            ),
            source_item(
                title="Head Chef",
                description="Kitchen work onsite",
                url="https://jobs.example.com/chef",
                job_id="3",
                work_mode="on-site",
                location="Paris",
            ),
        ]

    monkeypatch.setattr("app.services.discovery.runner.run_source", fake_run_source)
    run = client.post(f"/api/discovery/searches/{search['id']}/run")
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["candidates"] == 3
    assert result["imported"] == 2
    assert result["duplicates"] == 0
    assert calls == ["remotive"]

    jobs = client.get("/api/jobs?startup=true").json()
    assert jobs["total"] == 1
    acme = jobs["items"][0]
    assert acme["company"] == "Acme Robotics"
    assert acme["startup"] is True
    assert acme["funding_round"] == "seed"
    assert acme["saved_search_id"] == search["id"]
    assert acme["fit_score"] is not None

    again = client.post(f"/api/discovery/searches/{search['id']}/run")
    assert again.json()["imported"] == 0
    assert again.json()["duplicates"] == 2


def test_duplicate_search_names_are_rejected(client):
    create_profile(client)
    payload = {"name": "Same name", "sources": ["remotive"]}
    assert client.post("/api/discovery/searches/from-profile", json=payload).status_code == 201
    second = client.post("/api/discovery/searches/from-profile", json=payload)
    assert second.status_code == 422


def test_bulk_url_import_with_mocked_fetch(client, monkeypatch):
    create_profile(client)
    calls = []

    async def fake_import(url):
        calls.append(url)
        return source_item(
            url=url,
            title=f"Role {len(calls)}",
            company=f"Company {len(calls)}",
            source="url_import",
            job_id=url,
        )

    monkeypatch.setattr("app.services.discovery.runner.import_job_from_url", fake_import)
    response = client.post(
        "/api/discovery/import-urls",
        json={"urls": ["https://example.com/1", "https://example.com/2", "file:///etc/passwd"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 2
    assert len(body["errors"]) == 1
    assert len(calls) == 2


def test_remotive_source_normalisation():
    payload = {
        "jobs": [
            {
                "id": 42,
                "url": "https://remotive.com/jobs/42",
                "title": "Senior Python Engineer",
                "company_name": "Remote Co",
                "candidate_required_location": "EMEA",
                "job_type": "full_time",
                "publication_date": "2026-01-01T00:00:00",
                "description": "<p>Python FastAPI, salary $120k - $150k</p>",
                "tags": ["python"],
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "remotive.com"
        assert request.url.params.get("search")
        return httpx.Response(200, json=payload)

    async def run():
        async with mock_client(handler) as http:
            return await fetch_remotive({"titles": ["Backend Engineer"]}, http)

    jobs = asyncio.run(run())
    assert len(jobs) == 1
    assert jobs[0]["company"] == "Remote Co"
    assert jobs[0]["work_mode"] == "remote"
    assert jobs[0]["salary_min"] == 120000
    assert jobs[0]["source_job_id"] == "42"


def test_remoteok_and_rss_sources():
    def remoteok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"legal": "terms"},
                {
                    "id": 7,
                    "title": "ML Engineer",
                    "company": "AI Co",
                    "description": "<p>PyTorch remote</p>",
                    "url": "https://remoteok.com/7",
                    "location": "Worldwide",
                    "tags": ["ml"],
                },
            ],
        )

    rss = """<?xml version="1.0"?><rss><channel>
      <item><title>Startup X: Backend Engineer</title>
      <link>https://weworkremotely.com/jobs/1</link>
      <description><![CDATA[<p>Python remote</p>]]></description>
      <pubDate>Thu, 01 Jan 2026 00:00:00 GMT</pubDate></item>
    </channel></rss>"""

    def rss_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=rss)

    async def run():
        async with mock_client(remoteok_handler) as http:
            remote = await fetch_remoteok({}, http)
        async with mock_client(rss_handler) as http:
            rss_jobs = await fetch_weworkremotely({}, http)
        return remote, rss_jobs

    remote, rss_jobs = asyncio.run(run())
    assert len(remote) == 1
    assert remote[0]["title"] == "ML Engineer"
    assert rss_jobs[0]["company"] == "Startup X"
    assert rss_jobs[0]["title"] == "Backend Engineer"
    assert rss_jobs[0]["work_mode"] == "remote"


def test_greenhouse_ats_source():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "boards-api.greenhouse.io" in str(request.url)
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 9,
                        "title": "Backend Engineer",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/9",
                        "location": {"name": "Remote - EMEA"},
                        "content": "&lt;p&gt;Python and PostgreSQL&lt;/p&gt;",
                        "updated_at": "2026-01-01T00:00:00Z",
                    }
                ]
            },
        )

    async def run():
        async with mock_client(handler) as http:
            return await fetch_greenhouse(http, "Acme", "acme")

    jobs = asyncio.run(run())
    assert jobs[0]["company"] == "Acme"
    assert jobs[0]["source"] == "greenhouse:acme"
    assert "Python" in jobs[0]["description"]


def test_unknown_source_is_rejected():
    from app.services.discovery.search_sources import run_source
    from app.core.errors import AppError

    with pytest.raises(AppError):
        asyncio.run(run_source("linkedin", {}, httpx.AsyncClient()))


def test_google_jobs_adapter_with_mock_serpapi(client):
    from app.core.security import secret_store
    from app.services.discovery.search_sources import fetch_google_jobs

    secret_store.set("serpapi-key", "serp-test-key-123")
    enabled = client.put("/api/discovery/web-search", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    payload = {
        "jobs_results": [
            {
                "title": "Senior ML Engineer",
                "company_name": "Acme AI",
                "location": "Remote - EMEA",
                "description": "Remote worldwide. PyTorch and Python.",
                "via": "via LinkedIn",
                "share_link": "https://www.google.com/jobs/abc",
                "apply_options": [
                    {
                        "title": "Apply on Greenhouse",
                        "link": "https://boards.greenhouse.io/acmeai/jobs/5",
                    }
                ],
                "detected_extensions": {
                    "posted_at": "2 days ago",
                    "schedule_type": "Full-time",
                },
                "job_id": "abc123",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "serpapi.com"
        assert request.url.path.endswith("/search.json")
        assert request.url.params.get("engine") == "google_jobs"
        assert request.url.params.get("api_key") == "serp-test-key-123"
        return httpx.Response(200, json=payload)

    async def run():
        async with mock_client(handler) as http:
            return await fetch_google_jobs({"titles": ["ML Engineer"], "skills": ["Python"]}, http)

    jobs = asyncio.run(run())
    assert jobs[0]["title"] == "Senior ML Engineer"
    assert jobs[0]["source"] == "google_jobs"
    assert jobs[0]["external_apply_url"] == "https://boards.greenhouse.io/acmeai/jobs/5"
    settings = client.get("/api/discovery/web-search").json()
    assert settings["has_key"] is True
    assert "serp-test-key-123" not in client.get("/api/discovery/web-search").text


def test_google_jobs_requires_key(client):
    from app.core.security import secret_store
    from app.services.discovery.search_sources import fetch_google_jobs
    from app.core.errors import AppError

    secret_store.delete("serpapi-key")

    async def run():
        async with mock_client(lambda request: httpx.Response(200, json={})) as http:
            return await fetch_google_jobs({}, http)

    with pytest.raises(AppError):
        asyncio.run(run())


def test_himalayas_jobicy_and_new_ats_adapters():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "himalayas.app/jobs/api/search" in url:
            return httpx.Response(200, json={"jobs": [{
                "title": "Machine Learning Engineer", "companyName": "Acme",
                "description": "<p>Remote worldwide. Python.</p>",
                "applicationLink": "https://himalayas.app/jobs/ml", "guid": "h1",
                "locationRestrictions": [], "pubDate": 1700000000,
            }]})
        if "jobicy.com" in url:
            return httpx.Response(200, json={"jobs": [{
                "jobTitle": "Python Engineer", "companyName": "Beta",
                "jobDescription": "<p>Remote EMEA. Python.</p>",
                "url": "https://jobicy.com/jobs/1", "id": 1, "jobGeo": "EMEA",
                "jobType": ["full-time"], "pubDate": "2026-01-01",
            }]})
        if "apply.workable.com" in url:
            return httpx.Response(200, json={"jobs": [{
                "title": "AI Engineer", "shortcode": "W1",
                "url": "https://apply.workable.com/acme/j/W1/",
                "description": "<p>Python.</p>", "location": {"location_str": "Remote"},
            }]})
        if "recruitee.com" in url:
            return httpx.Response(200, json={"offers": [{
                "title": "Backend Python Engineer", "description": "<p>Remote.</p>",
                "careers_url": "https://acme.recruitee.com/o/be", "id": 2,
                "location": "Remote", "remote": True,
            }]})
        return httpx.Response(404)

    async def run():
        async with mock_client(handler) as client:
            himalayas = await fetch_himalayas({"titles": ["AI Engineer"]}, client)
            jobicy = await fetch_jobicy({"titles": ["Python Engineer"]}, client)
            workable = await fetch_workable(client, "Acme", "acme")
            recruitee = await fetch_recruitee(client, "Acme", "acme")
            return himalayas, jobicy, workable, recruitee

    himalayas, jobicy, workable, recruitee = asyncio.run(run())
    assert himalayas[0]["location"] == "Worldwide"
    assert himalayas[0]["source"] == "himalayas"
    assert jobicy[0]["employment_type"] == "full-time"
    assert workable[0]["application_url"].endswith("/j/W1/")
    assert recruitee[0]["work_mode"] == "remote"
