from __future__ import annotations

import httpx

from app.services import textutils
from app.services.discovery.sources import (
    canonicalize_url,
    import_job_from_url,
    parse_html_job,
)
from tests.conftest import DESCRIPTION, create_job, create_profile


def test_profile_crud_and_verification(client):
    profile = create_profile(client, verified=False)
    assert profile["verified"] is False
    assert profile["completeness"] > 50
    assert profile["data"]["skills"][0]["name"] == "Python"

    verified = client.post("/api/profile/verify", json={"verified": True})
    assert verified.status_code == 200
    assert verified.json()["verified"] is True

    updated = client.put(
        "/api/profile",
        json={"data": {**profile["data"], "headline": "Staff engineer"}, "verified": True},
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["headline"] == "Staff engineer"


def test_heuristic_job_requirements(client):
    job = create_job(client)
    requirements = job["requirements"]
    assert requirements["extraction_method"] == "heuristic"
    for skill in ("Python", "FastAPI", "PostgreSQL", "Docker", "Kubernetes", "Terraform"):
        assert skill in requirements["technical_skills"], requirements["technical_skills"]
    assert requirements["min_years_experience"] == 5
    assert requirements["application_questions"], requirements
    assert any("degree" in line.lower() for line in requirements["education_requirements"])
    assert requirements["mandatory_requirements"]
    assert requirements["responsibilities"]


def test_analysis_produces_evidence_and_gaps(client):
    create_profile(client)
    job = create_job(client)
    response = client.post(f"/api/jobs/{job['id']}/analyze?use_ai=false")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fit_score"] is not None and 0 <= body["fit_score"] <= 100
    fit = body["fit"]
    assert fit["method"] == "deterministic"
    assert fit["strong_evidence"]
    assert any("Python" in item for item in fit["strong_evidence"])
    assert fit["recommendation"] in {"strong_match", "possible_match", "poor_match"}
    assert fit["disclaimer"]
    # Kubernetes is preferred but absent: it must be surfaced, not fabricated
    assert any("Kubernetes" in item for item in fit["weak_evidence"])


def test_unknown_profile_information_is_not_fabricated(client):
    create_profile(
        client,
        work_authorization="",
        education=[],
        certifications=[],
    )
    job = create_job(client)
    response = client.post(f"/api/jobs/{job['id']}/analyze?use_ai=false")
    assert response.status_code == 200
    fit = response.json()["fit"]
    unknown = " ".join(fit["unknown_information"]).lower()
    assert "education" in unknown or "degree" in unknown
    assert "authorization" in unknown
    assert not any("certified" in item.lower() for item in fit["strong_evidence"])


def test_duplicate_jobs_are_detected(client):
    first = create_job(client, application_url="https://example.com/jobs/backend-1?utm_source=x")
    second = create_job(
        client,
        application_url="https://example.com/jobs/backend-2",
        source="manual",
    )
    assert first["id"] == second["id"]
    listing = client.get("/api/jobs").json()
    assert listing["total"] == 1


def test_job_status_and_filters(client):
    job = create_job(client)
    updated = client.patch(f"/api/jobs/{job['id']}", json={"status": "shortlisted"})
    assert updated.status_code == 200
    assert updated.json()["status"] == "shortlisted"
    assert client.get("/api/jobs?status=shortlisted").json()["total"] == 1
    assert client.get("/api/jobs?status=analyzed").json()["total"] == 0
    assert client.get("/api/jobs?search=Acme").json()["total"] == 1


def test_url_import_and_canonicalisation():
    html = """
    <html><head><title>Staff Engineer - Example Corp</title>
    <meta property="og:site_name" content="Example Corp"></head>
    <body><h1>Staff Engineer</h1>
    <p>Location: Remote (EU)</p>
    <p>We need 4+ years of Python and PostgreSQL experience.</p>
    <p>Salary: $120,000 - $160,000</p></body></html>
    """
    parsed = parse_html_job(html, "https://example.com/jobs/1?utm_campaign=abc")
    assert parsed["title"].startswith("Staff Engineer")
    assert parsed["company"] == "Example Corp"
    assert parsed["work_mode"] == "remote"
    assert parsed["salary_min"] == 120000
    assert parsed["salary_max"] == 160000
    assert parsed["currency"] == "USD"

    assert (
        canonicalize_url("https://Example.com/jobs/1/?utm_source=x&ref=y#frag")
        == "https://example.com/jobs/1"
    )


def test_import_from_url_with_mock_transport():
    import asyncio

    html = "<html><head><title>Data Engineer</title></head><body><h1>Data Engineer</h1><p>Python and SQL</p></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock:
            return await import_job_from_url("https://jobs.example.com/1", client=mock)

    result = asyncio.run(run())
    assert result["title"] == "Data Engineer"
    assert "Python and SQL" in result["description"]


def test_csv_import_and_duplicate_count(client):
    csv_content = (
        "title,company,location,description,application_url\n"
        "Backend Engineer,Acme Logistics,Berlin,Python FastAPI role,https://example.com/jobs/backend-1\n"
        "Data Analyst,Other Co,Remote,SQL and Excel,https://example.com/jobs/data-1\n"
    )
    response = client.post(
        "/api/jobs/import",
        files={"file": ("jobs.csv", csv_content.encode(), "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 2
    assert body["duplicates"] == 0
    assert client.get("/api/jobs").json()["total"] == 2

    again = client.post(
        "/api/jobs/import",
        files={"file": ("jobs.csv", csv_content.encode(), "text/csv")},
    )
    assert again.json()["duplicates"] == 2
    assert client.get("/api/jobs").json()["total"] == 2


def test_scoring_weights_are_configurable(client):
    create_profile(client)
    job = create_job(client)
    english = client.post(f"/api/jobs/{job['id']}/analyze?use_ai=false").json()["fit_score"]

    client.put(
        "/api/matching/weights",
        json={"skills": 0, "experience": 1, "education": 0, "location": 0, "seniority": 0, "preferred": 0},
    )
    experience_only = client.post(f"/api/jobs/{job['id']}/analyze?use_ai=false").json()["fit_score"]
    assert experience_only != english
    weights = client.get("/api/matching/weights").json()["weights"]
    assert weights["experience"] == 1.0


def test_text_utilities():
    assert textutils.detect_work_mode("This is a hybrid role in Berlin") == "hybrid"
    assert textutils.detect_work_mode("Fully remote") == "remote"
    assert textutils.parse_min_years("requires 3-5 years of experience") == 3
    assert "Python" in textutils.extract_skills("Python and JavaScript, not Javascript frameworks")
    assert "JavaScript" in textutils.extract_skills("experience with TypeScript and JavaScript")
    assert textutils.compact_key("Acme Logistics!") == "acmelogistics"
