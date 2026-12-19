from __future__ import annotations

import asyncio

import httpx
import pytest

from app.db.models import Job
from app.services.discovery.eligibility import extract_eligibility
from app.services.discovery.route import classify_route, resolve_job_route
from app.services.jobs_service import create_job
from tests.conftest import create_job as create_job_api


def test_global_remote_eligibility_is_explicit():
    worldwide = extract_eligibility(
        "This is a fully remote role. You can work from anywhere in the world.",
        "Remote",
        "remote",
    )
    assert worldwide["status"] == "worldwide"
    assert worldwide["global_evidence"]

    emea = extract_eligibility(
        "Remote within EMEA only. You must be located in Germany or Poland.",
        "EMEA",
        "remote",
    )
    assert emea["status"] == "country_specific"
    assert any("Germany" in value for value in emea["countries"])

    unknown = extract_eligibility("Remote role. Join our team.", "Remote", "remote")
    assert unknown["status"] == "unknown"
    assert any("Do not assume worldwide" in note for note in unknown["notes"])

    onsite = extract_eligibility("Python engineer in our Berlin office.", "Berlin", "on-site")
    assert onsite["status"] == "not_remote"

    contradiction = extract_eligibility(
        "Work from anywhere! However, you must be authorized to work in the United States.",
        "Remote",
        "remote",
    )
    assert contradiction["status"] == "country_specific"
    assert contradicties_note(contradiction)


def test_remote_role_with_occasional_in_person_meetups_stays_remote():
    info = extract_eligibility(
        "Canonical is a global distributed company with very few office-based roles. "
        "Teams meet two to four times yearly in person and have twice-yearly team sprints. "
        "This is a fully remote role open worldwide.",
        "Home based - Worldwide",
        "remote",
    )
    assert info["status"] == "worldwide"
    assert info["in_person_evidence"]


def test_office_only_location_overrides_remote_description():
    info = extract_eligibility(
        "You will be required to work on-site at our lab in Taipei.",
        "Office Based - Taipei, Taiwan",
        "remote",
    )
    assert info["status"] == "not_remote"


def contradicties_note(info: dict) -> bool:
    return any("restriction is treated as authoritative" in note for note in info["notes"])


def test_route_classification_evidence():
    route, provider, evidence = classify_route(
        "https://boards.greenhouse.io/acme/jobs/1", None
    )
    assert route == "APPLY_EXTERNALLY"
    assert provider == "Greenhouse"
    assert "Greenhouse" in evidence

    route, provider, evidence = classify_route(
        "https://www.linkedin.com/jobs/view/1", "https://acme.com/careers/1"
    )
    assert route == "APPLY_EXTERNALLY"
    assert provider == "employer site"

    route, provider, evidence = classify_route(
        "https://www.linkedin.com/jobs/view/1", "https://www.linkedin.com/jobs/view/1"
    )
    assert route == "UNKNOWN"
    assert "without verified native-apply metadata" in evidence.lower()

    route, provider, evidence = classify_route(
        "https://www.linkedin.com/jobs/view/1",
        "https://www.linkedin.com/jobs/view/1",
        source="linkedin",
        raw={"easy_apply": True},
    )
    assert route == "QUICK_APPLY"
    assert provider == "LinkedIn"


def test_jobs_are_created_with_initial_route_and_eligibility(db):
    ats_job, _ = create_job(
        db,
        {
            "title": "Backend Engineer",
            "company": "Acme",
            "application_url": "https://boards.greenhouse.io/acme/jobs/1",
            "description": "Remote worldwide. Python required.",
            "work_mode": "remote",
        },
    )
    assert ats_job.application_route == "APPLY_EXTERNALLY"
    assert ats_job.application_provider == "Greenhouse"
    assert ats_job.route_resolution_status == "resolved"
    assert ats_job.global_remote_eligibility == "worldwide"

    portal_job, _ = create_job(
        db,
        {
            "title": "ML Engineer",
            "company": "Portal Co",
            "application_url": "https://www.linkedin.com/jobs/view/99",
            "description": "Remote role",
            "work_mode": "remote",
        },
    )
    assert portal_job.application_route == "UNKNOWN"
    assert portal_job.route_resolution_status == "unresolved"


def _html(title: str, links: list[tuple[str, str]], canonical: str = "") -> str:
    anchors = "".join(f'<a href="{href}">{text}</a>' for text, href in links)
    return f"""<html><head><title>{title}</title>
      {'<link rel="canonical" href="' + canonical + '">' if canonical else ''}
      </head><body><h1>{title}</h1>{anchors}</body></html>"""


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_resolve_job_route_to_ats(db):
    job, _ = create_job(
        db,
        {
            "title": "Backend Engineer",
            "company": "Acme",
            "application_url": "https://jobboard.example/jobs/1",
            "description": "Remote worldwide. Python and FastAPI.",
            "work_mode": "remote",
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jobboard.example":
            return httpx.Response(
                200,
                text=_html(
                    "Backend Engineer",
                    [("Apply now", "https://boards.greenhouse.io/acme/jobs/9")],
                    canonical="https://jobboard.example/jobs/1-canonical",
                ),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    async def run():
        async with _client(handler) as client:
            return await resolve_job_route(db, job, client=client)

    result = asyncio.run(run())
    assert result["status"] == "resolved", result
    assert job.application_route == "APPLY_EXTERNALLY"
    assert job.application_provider == "Greenhouse"
    assert job.external_apply_url == "https://boards.greenhouse.io/acme/jobs/9"
    assert job.application_url == job.external_apply_url
    assert job.company_careers_url == "https://boards.greenhouse.io/acme"
    assert job.canonical_url == "https://jobboard.example/jobs/1-canonical"
    assert job.global_remote_eligibility == "worldwide"
    assert job.redirect_chain
    assert job.route_resolved_at is not None


def test_resolve_follows_redirects_and_blocks_on_403(db):
    job, _ = create_job(
        db,
        {
            "title": "ML Engineer",
            "company": "Other",
            "application_url": "https://start.example/job",
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "start.example":
            return httpx.Response(302, headers={"location": "https://finish.example/job"})
        if request.url.host == "finish.example":
            return httpx.Response(
                200,
                text=_html("ML Engineer", [("Apply", "https://jobs.lever.co/other/1")]),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(403)

    async def run():
        async with _client(handler) as client:
            return await resolve_job_route(db, job, client=client)

    result = asyncio.run(run())
    assert result["status"] == "resolved"
    assert job.application_provider == "Lever"
    assert len(job.redirect_chain) >= 1

    blocked_job, _ = create_job(
        db,
        {
            "title": "Blocked role",
            "company": "Blocked Co",
            "application_url": "https://blocked.example/jobs/1",
        },
    )

    def blocked_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    async def run_blocked():
        async with _client(blocked_handler) as client:
            return await resolve_job_route(db, blocked_job, client=client)

    blocked = asyncio.run(run_blocked())
    assert blocked["status"] == "blocked"
    assert blocked_job.route_resolution_status == "blocked"


def test_ambiguous_apply_links_are_flagged(db):
    job, _ = create_job(
        db,
        {
            "title": "Ambiguous",
            "company": "Two Boards",
            "application_url": "https://listing.example/jobs/2",
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "listing.example":
            return httpx.Response(
                200,
                text=_html(
                    "Ambiguous",
                    [
                        ("Apply on Greenhouse", "https://boards.greenhouse.io/twoboards/jobs/1"),
                        ("Apply on Lever", "https://jobs.lever.co/twoboards/2"),
                    ],
                ),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    async def run():
        async with _client(handler) as client:
            return await resolve_job_route(db, job, client=client)

    result = asyncio.run(run())
    assert result["status"] == "ambiguous"
    assert job.external_apply_url is None
    assert job.raw["candidate_apply_url"]
    assert job.route_resolution_status == "ambiguous"


def test_same_host_apply_page_resolves_to_canonical_ats(db):
    job, _ = create_job(
        db,
        {
            "title": "Backend Engineer",
            "company": "Canonical Co",
            "application_url": "https://listing.example/jobs/5",
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "listing.example" and request.url.path == "/jobs/5":
            return httpx.Response(
                200,
                text=_html("Backend Engineer", [("Apply", "/jobs/5/apply")]),
                headers={"content-type": "text/html"},
            )
        if request.url.host == "listing.example" and request.url.path == "/jobs/5/apply":
            return httpx.Response(
                200,
                text=(
                    '<html><head><link rel="canonical" '
                    'href="https://job-boards.greenhouse.io/canonicalco/jobs/9"></head>'
                    "<body><p>Apply form</p></body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    async def run():
        async with _client(handler) as client:
            return await resolve_job_route(db, job, client=client)

    result = asyncio.run(run())
    assert result["status"] == "resolved", result
    assert job.application_route == "APPLY_EXTERNALLY"
    assert job.application_provider == "Greenhouse"
    assert job.external_apply_url == "https://job-boards.greenhouse.io/canonicalco/jobs/9"


def test_manual_route_approval(client):
    job = create_job_api(
        client,
        application_url="https://listing.example/jobs/manual",
        source="manual-route",
    )
    response = client.post(
        f"/api/jobs/{job['id']}/route",
        json={
            "application_url": "https://jobs.lever.co/acme/manual-role",
            "route": "APPLY_EXTERNALLY",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route_resolution_status"] == "resolved"
    assert body["application_route"] == "APPLY_EXTERNALLY"
    assert body["application_provider"] == "Lever"
    assert body["external_apply_url"] == "https://jobs.lever.co/acme/manual-role"
    assert body["application_url"] == "https://jobs.lever.co/acme/manual-role"


def test_bare_location_countries_are_country_specific():
    for location, country in (
        ("USA", "United States"),
        ("US", "United States"),
        ("UK", "United Kingdom"),
        ("Austria", "Austria"),
        ("Eswatini", "Eswatini"),
    ):
        info = extract_eligibility("Remote Python and AI role.", location, "remote")
        assert info["status"] == "country_specific", (location, info)
        assert country in info["countries"], (location, info)
