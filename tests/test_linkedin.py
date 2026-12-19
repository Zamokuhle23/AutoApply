from __future__ import annotations

import pytest

from app.services.browser.manager import BrowserSession, manager
from app.services.linkedin.service import preview_from_html, search_url
from app.schemas.profile import ProfileData
from tests.conftest import profile_payload


LINKEDIN_HTML = """
<html><body>
<h1 class="top-card-layout__title">Senior Python Engineer</h1>
<a class="topcard__org-name-link">Example Robotics GmbH</a>
<span class="topcard__flavor--bullet">Worldwide</span>
<div class="description__text">
  We are fully remote and you can work from anywhere in the world. Python, FastAPI,
  PostgreSQL. This is a global remote role open to candidates worldwide.
</div>
<a href="https://boards.greenhouse.io/examplerobotics/jobs/123">Apply now</a>
<p>Easy Apply</p>
</body></html>
"""

NOT_GLOBAL_HTML = """
<html><body>
<h1>Backend Engineer</h1>
<a class="topcard__org-name-link">US Startup</a>
<span class="topcard__flavor--bullet">Remote - United States</span>
<div class="description__text">Remote role. You must be located in the United States and
authorized to work in the US. No worldwide remote.</div>
<a href="https://jobs.lever.co/usstartup/1">Apply</a>
</body></html>
"""


def test_global_linkedin_preview_and_external_link():
    preview = preview_from_html(
        LINKEDIN_HTML, "https://www.linkedin.com/jobs/view/123456789"
    )
    assert preview["title"] == "Senior Python Engineer"
    assert preview["company"] == "Example Robotics GmbH"
    assert preview["location"] == "Worldwide"
    assert preview["global_ok"] is True
    assert preview["easy_apply"] is True
    assert preview["external_apply_url"] == "https://boards.greenhouse.io/examplerobotics/jobs/123"
    assert preview["linkedin_job_id"] == "123456789"


def test_non_global_linkedin_job_is_rejected():
    preview = preview_from_html(
        NOT_GLOBAL_HTML, "https://www.linkedin.com/jobs/view/999"
    )
    assert preview["global_ok"] is False
    assert "worldwide" not in preview["global_reason"].lower() or "not" in preview["global_reason"].lower()


def test_linkedin_search_url_is_remote_filtered():
    url = search_url(ProfileData.model_validate(profile_payload()))
    assert "linkedin.com/jobs/search" in url
    assert "f_WT=2" in url
    assert "location=Worldwide" in url


def test_import_global_linkedin_job(client, monkeypatch):
    from app.services.linkedin import service as linkedin_service

    create_profile = __import__("tests.conftest", fromlist=["create_profile"]).create_profile
    create_profile(client)

    async def fake_capture(session):
        return preview_from_html(LINKEDIN_HTML, "https://www.linkedin.com/jobs/view/123456789")

    monkeypatch.setattr(linkedin_service, "capture_current", fake_capture)
    session = BrowserSession(id="testlink1", job_id=0, application_id=0, url="https://linkedin.com")
    manager.sessions[session.id] = session
    try:
        response = client.post(f"/api/linkedin/sessions/{session.id}/import")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["created"] is True
        job = client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["source"] == "linkedin"
        assert job["application_route"] == "APPLY_EXTERNALLY"
        assert job["external_apply_url"].startswith("https://boards.greenhouse.io/")
        assert job["listing_url"].startswith("https://www.linkedin.com/jobs/view/")
    finally:
        manager.sessions.pop(session.id, None)


def test_import_non_global_linkedin_job_is_blocked(client, monkeypatch):
    from app.services.linkedin import service as linkedin_service

    create_profile = __import__("tests.conftest", fromlist=["create_profile"]).create_profile
    create_profile(client)

    async def fake_capture(session):
        return preview_from_html(NOT_GLOBAL_HTML, "https://www.linkedin.com/jobs/view/999")

    monkeypatch.setattr(linkedin_service, "capture_current", fake_capture)
    session = BrowserSession(id="testlink2", job_id=0, application_id=0, url="https://linkedin.com")
    manager.sessions[session.id] = session
    try:
        response = client.post(f"/api/linkedin/sessions/{session.id}/import")
        assert response.status_code == 422
        assert "worldwide" in response.json()["detail"].lower()
    finally:
        manager.sessions.pop(session.id, None)
