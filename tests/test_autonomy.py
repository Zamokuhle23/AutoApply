from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import get_settings
from tests.conftest import create_job, create_profile


def _safe_form_html(success: bool = True) -> str:
    action = (
        "event.preventDefault(); document.body.innerHTML='<h1>Thank you for applying</h1>';"
        if success
        else "event.preventDefault();"
    )
    return f"""<!doctype html><html><body>
    <h1>Apply</h1>
    <form onsubmit="{action}">
      <label for="fn">First name</label><input id="fn" name="first_name" required>
      <label for="ln">Last name</label><input id="ln" name="last_name" required>
      <label for="em">Email</label><input id="em" name="email" type="email" required>
      <label for="ph">Phone</label><input id="ph" name="phone">
      <button type="submit">Submit application</button>
    </form>
    <p>Privacy policy</p>
    </body></html>"""


def _legal_form_html() -> str:
    return _safe_form_html().replace(
        "<h1>Apply</h1>",
        "<h1>Apply</h1><p>I certify that the information provided is true and authorize a "
        "background check.</p>",
    )


def _captcha_form_html() -> str:
    return _safe_form_html().replace(
        "<h1>Apply</h1>",
        "<h1>Apply</h1><div>Please complete the CAPTCHA to continue</div>",
    )


def _unknown_required_html() -> str:
    return _safe_form_html().replace(
        "</form>",
        '<label for="cl">Security clearance level</label><input id="cl" required>'
        "</form>",
    )


def _mock_job(client, html: str, name: str) -> dict:
    path = get_settings().data_dir / name
    path.write_text(html, encoding="utf-8")
    return create_job(client, application_url=path.as_uri(), source="autonomy-mock")


def _approved_docs(client, job_id: int) -> list[dict]:
    documents = client.post(
        "/api/documents/generate",
        json={"job_id": job_id, "kinds": ["cv", "cover_letter"]},
    ).json()["documents"]
    for document in documents:
        response = client.post(f"/api/documents/{document['id']}/approve")
        assert response.status_code == 200, response.text
    return documents


def _ready(client, job_id: int) -> dict:
    response = client.patch(f"/api/jobs/{job_id}", json={"status": "ready_to_apply"})
    assert response.status_code == 200, response.text
    return response.json()


def _set_autonomy(client, **overrides) -> dict:
    defaults = client.get("/api/autonomy").json()["settings"]
    defaults.update(overrides)
    response = client.put("/api/autonomy", json=defaults)
    assert response.status_code == 200, response.text
    return response.json()["settings"]


def _run(client, headed: bool = False, limit: int = 1) -> dict:
    response = client.post(
        f"/api/autonomy/run?limit={limit}&headed={'true' if headed else 'false'}"
    )
    assert response.status_code == 200, response.text
    return response.json()


def _close(client, result: dict) -> None:
    for item in result.get("results", []):
        session_id = item.get("session_id")
        if session_id:
            client.post(f"/api/browser/sessions/{session_id}/close")


def _skip_if_no_browser() -> None:
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:  # pragma: no cover
        pytest.skip("Playwright is not installed")


def test_autonomy_defaults_and_persistence(client):
    status = client.get("/api/autonomy").json()
    settings = status["settings"]
    assert settings == {
        "auto_fill_applications": True,
        "auto_attach_approved_documents": True,
        "auto_submit_applications": False,
        "auto_accept_legal_declarations": False,
        "stop_on_captcha": True,
        "require_review_for_unknown_fields": True,
    }
    updated = _set_autonomy(
        client,
        auto_submit_applications=True,
        auto_accept_legal_declarations=True,
        stop_on_captcha=False,
        require_review_for_unknown_fields=False,
    )
    assert updated["auto_submit_applications"] is True
    assert updated["auto_accept_legal_declarations"] is True
    assert updated["stop_on_captcha"] is False
    assert updated["require_review_for_unknown_fields"] is False

    reloaded = client.get("/api/autonomy").json()["settings"]
    assert reloaded == updated


def test_autonomy_fills_and_submits_safe_application(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _safe_form_html(), "autonomy-safe.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)

    result = _run(client)
    assert result["submitted"] == 1
    assert result["results"][0]["status"] == "submitted"
    application = client.get(f"/api/applications?status=submitted").json()
    assert application[0]["status"] == "submitted"
    assert application[0]["applied_at"]
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "submitted"
    logs = client.get("/api/logs?limit=100").json()
    assert any(entry["event"] == "application_submitted_automatically" for entry in logs)


def test_autonomy_auto_submit_disabled_stops_for_review(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _safe_form_html(), "autonomy-review.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=False)

    result = _run(client)
    try:
        assert result["submitted"] == 0
        assert result["results"][0]["status"] == "ready_for_review"
        assert client.get("/api/applications?status=submitted").json() == []
        assert client.get(f"/api/jobs/{job['id']}").json()["status"] in {
            "ready_to_apply",
            "application_started",
        }
    finally:
        _close(client, result)


def test_autonomy_never_accepts_legal_declarations_even_when_enabled(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _legal_form_html(), "autonomy-legal.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(
        client,
        auto_submit_applications=True,
        auto_accept_legal_declarations=True,
        require_review_for_unknown_fields=False,
    )

    result = _run(client)
    try:
        assert result["submitted"] == 0
        assert result["results"][0]["status"] == "needs_human"
        assert result["results"][0]["legal_blockers"]
        assert client.get("/api/applications?status=submitted").json() == []
    finally:
        _close(client, result)


def test_autonomy_pauses_on_captcha(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _captcha_form_html(), "autonomy-captcha.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)

    result = _run(client)
    try:
        assert result["submitted"] == 0
        assert result["results"][0]["status"] == "paused"
        assert "captcha" in result["results"][0]["message"].lower()
    finally:
        _close(client, result)


def test_autonomy_pauses_on_unknown_required_field(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _unknown_required_html(), "autonomy-unknown.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)

    result = _run(client)
    try:
        assert result["submitted"] == 0
        assert result["results"][0]["status"] == "paused"
        assert result["results"][0]["unknown_required"]
    finally:
        _close(client, result)


def test_autonomy_skips_without_approved_documents(client):
    create_profile(client)
    job = _mock_job(client, _safe_form_html(), "autonomy-no-docs.html")
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)
    result = _run(client)
    assert result["submitted"] == 0
    assert result["results"][0]["status"] == "skipped"
    assert "approved" in result["results"][0]["message"].lower()


def test_autonomy_skips_unresolved_http_route(client):
    create_profile(client)
    job = create_job(
        client,
        application_url="https://example.com/jobs/unresolved-route",
        source="autonomy-http",
    )
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)
    result = _run(client)
    assert result["submitted"] == 0
    assert result["results"][0]["status"] == "skipped"
    assert "route" in result["results"][0]["message"].lower()


def test_autonomy_does_not_submit_newsletter_only_page(client):
    _skip_if_no_browser()
    create_profile(client)
    html = """<!doctype html><html><body>
    <h1>Job listing</h1>
    <form onsubmit="event.preventDefault(); document.body.innerHTML='<h1>Thank you for applying</h1>';">
      <label for="sub">Email address Subscribe</label><input id="sub" name="email">
      <button type="submit">Apply</button>
    </form></body></html>"""
    job = _mock_job(client, html, "autonomy-newsletter.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True, require_review_for_unknown_fields=False)
    result = _run(client)
    try:
        assert result["submitted"] == 0
        assert result["results"][0]["status"] == "paused"
        assert "no application fields" in result["results"][0]["message"].lower()
    finally:
        _close(client, result)


def test_resume_after_manual_captcha_submits(client):
    _skip_if_no_browser()
    create_profile(client)
    html = _captcha_form_html().replace(
        "</body>",
        "<script>setTimeout(() => document.querySelector('div')?.remove(), 900);</script></body>",
    )
    job = _mock_job(client, html, "autonomy-resume.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)
    first = _run(client)
    assert first["paused"] == 1
    session_id = first["results"][0]["session_id"]
    import time

    time.sleep(1.6)
    response = client.post(f"/api/autonomy/resume/{session_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "submitted", body
    applications = client.get("/api/applications?status=submitted").json()
    assert applications and applications[0]["status"] == "submitted"


def test_autonomy_skips_in_person_form_for_remote_only_profile(client):
    _skip_if_no_browser()
    create_profile(client)
    profile = client.get("/api/profile").json()["data"]
    profile["preferences"]["work_modes"] = ["remote"]
    client.put("/api/profile", json={"data": profile, "verified": True})
    html = _safe_form_html().replace(
        '<label for="ph">Phone</label><input id="ph" name="phone">',
        '<label for="ph">Phone</label><input id="ph" name="phone">'
        '<label for="onsite">Are you able to work onsite 5 days per week?*</label>'
        '<select id="onsite" required><option value="">Select...</option><option>Yes</option>'
        "<option>No</option></select>",
    )
    job = _mock_job(client, html, "autonomy-onsite.html")
    client.patch(f"/api/jobs/{job['id']}", json={"work_mode": "remote"})
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)
    result = _run(client)
    assert result["submitted"] == 0
    assert result["results"][0]["status"] == "skipped"
    assert "in-person" in result["results"][0]["message"].lower()
    assert client.get("/api/applications?status=submitted").json() == []


def test_autonomy_skips_captcha_when_stop_on_captcha_disabled(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _mock_job(client, _captcha_form_html(), "autonomy-captcha-skip.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(
        client,
        auto_submit_applications=True,
        stop_on_captcha=False,
    )
    result = _run(client, limit=1)
    assert result["submitted"] == 0
    assert result["results"][0]["status"] == "captcha_pending"
    assert "captcha" in result["results"][0]["message"].lower()
    queue = client.get("/api/autonomy/queue")
    assert queue.status_code == 200
    assert len(queue.json()) == 1
    assert queue.json()[0]["session_id"] == result["results"][0]["session_id"]
    assert client.get("/api/applications?status=submitted").json() == []
    _close(client, result)


def test_autonomy_skips_job_without_remote_evidence(client):
    _skip_if_no_browser()
    create_profile(client)
    profile = client.get("/api/profile").json()["data"]
    profile["preferences"]["work_modes"] = ["remote"]
    client.put("/api/profile", json={"data": profile, "verified": True})
    job = _mock_job(client, _safe_form_html(), "autonomy-not-remote.html")
    _approved_docs(client, job["id"])
    _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True)
    result = _run(client)
    assert result["submitted"] == 0
    assert result["results"][0]["status"] == "skipped"
    assert "no remote evidence" in result["results"][0]["message"].lower()


def test_captcha_queued_but_batch_continues_to_safe_job(client):
    _skip_if_no_browser()
    create_profile(client)
    safe = _mock_job(client, _safe_form_html(), "autonomy-batch-safe.html")
    captcha_path = get_settings().data_dir / "autonomy-batch-captcha.html"
    captcha_path.write_text(_captcha_form_html(), encoding="utf-8")
    captcha = create_job(
        client,
        application_url=captcha_path.as_uri(),
        source="autonomy-captcha",
        title="Captcha Test Role",
        company="Captcha Co",
    )
    for job in (safe, captcha):
        _approved_docs(client, job["id"])
        _ready(client, job["id"])
    _set_autonomy(client, auto_submit_applications=True, stop_on_captcha=False)
    result = _run(client, limit=2)
    try:
        statuses = {item["job_id"]: item["status"] for item in result["results"]}
        assert statuses[captcha["id"]] == "captcha_pending"
        assert statuses[safe["id"]] == "submitted"
        assert result["submitted"] == 1
        queue = client.get("/api/autonomy/queue").json()
        assert len(queue) == 1
        assert queue[0]["job_id"] == captcha["id"]
    finally:
        _close(client, result)
