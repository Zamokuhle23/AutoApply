from __future__ import annotations

import time
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services.browser.manager import map_field, profile_values
from app.schemas.profile import ProfileData
from tests.conftest import create_job, create_profile, profile_payload


def test_field_mapping_is_conservative():
    values = profile_values(ProfileData.model_validate(profile_payload()))
    first = map_field({"label": "First name", "name": "fname", "type": "text"}, values)
    assert first[0] == "first_name"
    assert first[1] == "Ada"
    email = map_field({"label": "Email address", "name": "email"}, values)
    assert email[0] == "email"
    linkedin = map_field({"label": "LinkedIn profile", "name": "url"}, values)
    assert linkedin[0] == "linkedin"
    ambiguous = map_field({"label": "Favourite colour", "name": "colour"}, values)
    assert ambiguous[0] is None
    consent = map_field({"label": "I consent to the privacy terms", "type": "checkbox"}, values)
    assert consent[0] is None
    legal = map_field({"label": "Privacy policy acknowledgement", "name": "privacy"}, values)
    assert legal[0] is None
    file_field = map_field({"label": "Resume", "type": "file"}, values)
    assert file_field[0] is None
    missing = map_field({"label": "Work authorization"}, {"work_authorization": ""})
    assert missing[0] is None
    assert "no value" in missing[2]


def test_mock_page_is_created(tmp_path):
    page = tmp_path / "apply.html"
    page.write_text("<html><body>mock</body></html>", encoding="utf-8")
    assert page.exists()


def _mock_form_html(*, success: bool, with_captcha: bool = False, file_input: bool = True) -> str:
    action = (
        "event.preventDefault(); document.body.innerHTML='<h1>Thank you for applying</h1>';"
        if success
        else "event.preventDefault();"
    )
    captcha = (
        "<div id='captcha'>Please complete the CAPTCHA to continue</div>"
        if with_captcha
        else ""
    )
    file_input_html = (
        "<label for='resume'>Resume/CV</label><input id='resume' type='file' name='resume'>"
        if file_input
        else ""
    )
    return f"""<!doctype html><html><body>
    <h1>Apply for Backend Engineer</h1>
    {captcha}
    <form onsubmit="{action}">
      <label for="fn">First name</label><input id="fn" name="first_name">
      <label for="ln">Last name</label><input id="ln" name="last_name">
      <label for="em">Email</label><input id="em" type="email" name="email">
      <label for="ph">Phone</label><input id="ph" name="phone">
      <label for="co">Current company</label><input id="co" name="company">
      <label for="li">LinkedIn</label><input id="li" name="linkedin">
      <label for="mystery">Favourite colour</label><input id="mystery" name="colour">
      <label><input type="checkbox" name="consent"> I consent to the privacy terms</label>
      {file_input_html}
      <label for="why">Why do you want this role?</label>
      <textarea id="why" name="why"></textarea>
      <button type="submit">Submit application</button>
    </form>
    <p>Privacy policy</p>
    </body></html>"""


def _create_mock_job(client, html: str, name: str) -> dict:
    path = get_settings().data_dir / name
    path.write_text(html, encoding="utf-8")
    return create_job(client, application_url=path.as_uri(), source="mock")


def _skip_if_no_browser() -> None:
    try:
        from playwright.async_api import async_playwright

        _ = async_playwright
    except ImportError:  # pragma: no cover
        pytest.skip("Playwright is not installed")


def test_browser_fill_and_explicit_submission(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _create_mock_job(client, _mock_form_html(success=True), "mock-apply.html")
    documents = client.post(
        "/api/documents/generate", json={"job_id": job["id"], "kinds": ["cv"]}
    ).json()["documents"]
    approved = client.post(f"/api/documents/{documents[0]['id']}/approve")
    assert approved.status_code == 200, approved.text

    started = client.post(
        "/api/browser/sessions", json={"job_id": job["id"], "headed": False}
    )
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session = started.json()
    session_id = session["session_id"]
    try:
        assert session["paused_reason"] is None

        filled = client.post(f"/api/browser/sessions/{session_id}/fill").json()
        keys = {item["key"] for item in filled["filled"]}
        assert {"first_name", "last_name", "email", "phone", "current_company", "linkedin"} <= keys
        assert "document" in keys
        skipped_labels = " ".join(item["label"] for item in filled["skipped"]).lower()
        assert "colour" in skipped_labels
        assert "consent" in skipped_labels
        assert filled["paused_reason"] is None

        bad = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": False, "typed_confirmation": "SUBMIT"},
        )
        assert bad.status_code == 409
        assert "nothing was submitted" in bad.json()["detail"].lower()

        wrong_text = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": True, "typed_confirmation": "yes"},
        )
        assert wrong_text.status_code == 409

        submitted = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": True, "typed_confirmation": "SUBMIT"},
        )
        assert submitted.status_code == 200, submitted.text
        body = submitted.json()
        assert body["verified"] is True

        applications = client.get("/api/applications").json()
        assert applications[0]["status"] == "submitted"
        assert applications[0]["applied_at"] is not None
        assert applications[0]["submission_confirmed_at"] is not None
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")


def test_submission_without_success_state_is_not_marked_submitted(client):
    _skip_if_no_browser()
    create_profile(client)
    job = _create_mock_job(client, _mock_form_html(success=False), "mock-apply-noverify.html")
    started = client.post(
        "/api/browser/sessions", json={"job_id": job["id"], "headed": False}
    )
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session_id = started.json()["session_id"]
    try:
        result = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": True, "typed_confirmation": "SUBMIT"},
        )
        assert result.status_code == 200, result.text
        assert result.json()["verified"] is False
        applications = client.get("/api/applications").json()
        assert applications[0]["status"] == "application_started"
        assert applications[0]["applied_at"] is None
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")


def test_captcha_pauses_and_blocks_submission(client):
    _skip_if_no_browser()
    html = _mock_form_html(success=True, with_captcha=True, file_input=False)
    create_profile(client)
    job = _create_mock_job(client, html, "mock-apply-captcha.html")

    started = client.post(
        "/api/browser/sessions", json={"job_id": job["id"], "headed": False}
    )
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session_id = started.json()["session_id"]
    try:
        assert started.json()["paused_reason"]
        assert "captcha" in started.json()["paused_reason"].lower()

        blocked = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": True, "typed_confirmation": "SUBMIT"},
        )
        assert blocked.status_code == 409
        assert "captcha" in blocked.json()["detail"].lower()

        filled = client.post(f"/api/browser/sessions/{session_id}/fill")
        assert filled.status_code == 200
        assert any(item["key"] == "email" for item in filled.json()["filled"])

        rechecked = client.post(f"/api/browser/sessions/{session_id}/recheck")
        assert rechecked.status_code == 200
        assert rechecked.json()["paused_reason"] is not None

        applications = client.get("/api/applications").json()
        assert applications[0]["status"] == "application_started"
        assert applications[0]["applied_at"] is None
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")


def test_manual_solve_then_recheck_allows_submission(client):
    _skip_if_no_browser()
    html = _mock_form_html(success=True, with_captcha=True, file_input=False).replace(
        "</body>",
        "<script>setTimeout(() => document.getElementById('captcha')?.remove(), 1000);</script></body>",
    )
    create_profile(client)
    job = _create_mock_job(client, html, "mock-apply-captcha-solved.html")

    started = client.post(
        "/api/browser/sessions", json={"job_id": job["id"], "headed": False}
    )
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session_id = started.json()["session_id"]
    try:
        time.sleep(2.0)
        rechecked = client.post(f"/api/browser/sessions/{session_id}/recheck")
        assert rechecked.status_code == 200
        assert rechecked.json()["paused_reason"] is None

        submitted = client.post(
            f"/api/browser/sessions/{session_id}/submit",
            json={"confirm": True, "typed_confirmation": "SUBMIT"},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["verified"] is True
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")


def test_application_fact_mapping():
    from app.schemas.profile import ApplicationFact

    data = ProfileData.model_validate(profile_payload())
    data.application_facts = [
        ApplicationFact(
            key="visa_sponsorship",
            label="Do you require visa sponsorship?",
            value="No, I do not require sponsorship.",
        )
    ]
    values = profile_values(data)
    field = {
        "label": "Will you now or in the future require visa sponsorship?",
        "name": "sponsorship",
        "type": "text",
    }
    key, value, reason = map_field(field, values, data.application_facts)
    assert key is not None
    assert "do not require" in value.lower()
    assert "fact" in reason.lower()


def test_dropdowns_and_generic_attachments_fill(client):
    _skip_if_no_browser()
    create_profile(client)
    html = """<!doctype html><html><body>
    <h1>Apply</h1>
    <form onsubmit="event.preventDefault();">
      <label for="fn">First name</label><input id="fn" name="first_name" required>
      <label for="country">Country</label>
      <select id="country" name="country" required>
        <option value="">Select...</option>
        <option>Germany</option><option>Eswatini</option>
      </select>
      <label for="eng">English level proficiency</label>
      <select id="eng" name="english_level">
        <option value="">Select...</option>
        <option>Fluent</option><option>Native</option>
      </select>
      <label>Attach</label><input type="file" name="file1">
      <label>Attach</label><input type="file" name="file2">
      <button type="submit">Submit</button>
    </form></body></html>"""
    job = _create_mock_job(client, html, "mock-select-attach.html")
    documents = client.post(
        "/api/documents/generate", json={"job_id": job["id"], "kinds": ["cv", "cover_letter"]}
    ).json()["documents"]
    for document in documents:
        assert client.post(f"/api/documents/{document['id']}/approve").status_code == 200
    started = client.post("/api/browser/sessions", json={"job_id": job["id"], "headed": False})
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session_id = started.json()["session_id"]
    try:
        result = client.post(f"/api/browser/sessions/{session_id}/fill").json()
        filled = result["filled"]
        assert any(item["key"] == "country" and item["value"] == "Germany" for item in filled)
        assert any(item["key"] == "english_level" and item["value"] == "Fluent" for item in filled)
        docs = [item for item in filled if item["key"] == "document"]
        assert len(docs) == 2
        assert "cv" in docs[0]["value"].lower()
        assert "cover" in docs[1]["value"].lower()
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")


def test_profile_location_beats_generic_location_fact():
    from app.schemas.profile import ApplicationFact

    data = ProfileData.model_validate(profile_payload())
    data.location = "Berlin, Germany"
    data.application_facts = [
        ApplicationFact(
            key="current_role_remote",
            label="Current role location",
            value="Remote global team headquartered in the UK",
        )
    ]
    values = profile_values(data)
    key, value, _ = map_field(
        {"label": "Current Location", "name": "location"}, values, data.application_facts
    )
    assert key == "location"
    assert value == "Berlin, Germany"


def test_published_salary_range_fills_salary_field(client):
    _skip_if_no_browser()
    create_profile(client)
    html = """<!doctype html><html><body><form onsubmit="event.preventDefault();">
      <h1>Apply</h1>
      <label for="sal">What are your annual gross salary expectations in euros?</label>
      <input id="sal" name="salary" type="number" required>
      <button type="submit">Submit</button>
    </form></body></html>"""
    path = get_settings().data_dir / "mock-salary.html"
    path.write_text(html, encoding="utf-8")
    job = create_job(
        client,
        application_url=path.as_uri(),
        source="mock-salary",
        title="Remote Backend Engineer",
        company="Salary Co",
        work_mode="remote",
        salary_min=80000,
        salary_max=130000,
        currency="EUR",
    )
    started = client.post("/api/browser/sessions", json={"job_id": job["id"], "headed": False})
    if started.status_code != 200:
        pytest.skip(f"Browser could not start: {started.text}")
    session_id = started.json()["session_id"]
    try:
        result = client.post(f"/api/browser/sessions/{session_id}/fill").json()
        salary = next(
            (item for item in result["filled"] if item["key"] == "job_salary_range"), None
        )
        assert salary is not None
        assert salary["value"] == "80000"
    finally:
        client.post(f"/api/browser/sessions/{session_id}/close")
