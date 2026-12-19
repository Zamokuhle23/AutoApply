from __future__ import annotations

import httpx

from tests.conftest import create_job, create_profile


def configure_smtp(client, *, daily_limit: int = 10, password: str = "smtp-secret-12345"):
    response = client.put(
        "/api/outreach/settings",
        json={
            "host": "smtp.example.com",
            "port": 587,
            "username": "me@example.com",
            "from_email": "me@example.com",
            "from_name": "Ada Example",
            "use_tls": True,
            "use_ssl": False,
            "daily_limit": daily_limit,
            "password": password,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_contact(client, job_id: int | None = None, email: str = "founder@acme.example") -> dict:
    response = client.post(
        "/api/outreach/contacts",
        json={
            "company": "Acme Logistics",
            "name": "Sam Founder",
            "role": "founder",
            "email": email,
            "job_id": job_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_draft(client, job_id: int, contact_id: int, angle: str = "") -> dict:
    response = client.post(
        "/api/outreach/drafts",
        json={"job_id": job_id, "contact_id": contact_id, "tone": "professional", "angle": angle},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_smtp_settings_never_return_password(client):
    settings = client.get("/api/outreach/settings").json()
    assert settings["configured"] is False
    assert settings["has_password"] is False

    saved = configure_smtp(client)
    assert saved["has_password"] is True
    assert saved["configured"] is True
    text = client.get("/api/outreach/settings").text
    assert "smtp-secret-12345" not in text
    assert "smtp-secret-12345" not in client.get("/api/export").text

    cleared = client.put(
        "/api/outreach/settings",
        json={
            "host": "smtp.example.com",
            "port": 587,
            "from_email": "me@example.com",
            "username": "me@example.com",
            "daily_limit": 5,
            "clear_password": True,
        },
    ).json()
    assert cleared["has_password"] is False

    invalid = client.put(
        "/api/outreach/settings",
        json={"host": "smtp.example.com", "port": 587, "from_email": "not-an-email"},
    )
    assert invalid.status_code == 422


def test_contacts_validation_and_discovery(client, monkeypatch):
    job = create_job(client, application_url="https://example.com/apply")
    bad = client.post(
        "/api/outreach/contacts",
        json={"company": "Acme", "email": "not-an-email"},
    )
    assert bad.status_code == 422
    contact = add_contact(client, job_id=job["id"])
    assert contact["email"] == "founder@acme.example"
    duplicate = client.post(
        "/api/outreach/contacts",
        json={"company": "Acme Logistics", "email": "founder@acme.example"},
    )
    assert duplicate.status_code == 422

    html = (
        "<html><body>"
        "<a href='mailto:founder@acme.example?subject=Hi'>Email the founder</a>"
        "<p>hr@acme.example</p><p>noreply@acme.example</p><p>privacy@acme.example</p>"
        "</body></html>"
    )

    async def fake_fetch(url):
        return {"html": html, "final_url": url}

    monkeypatch.setattr("app.services.outreach.contacts.fetch_page", fake_fetch)
    found = client.post("/api/outreach/contacts/discover", json={"job_id": job["id"]})
    assert found.status_code == 200, found.text
    emails = found.json()["emails"]
    assert "founder@acme.example" in emails
    assert "hr@acme.example" in emails
    assert not any("noreply" in email for email in emails)
    assert not any("privacy" in email for email in emails)

    assert client.delete(f"/api/outreach/contacts/{contact['id']}").status_code == 200


def test_draft_requires_verified_profile(client):
    create_profile(client, verified=False)
    job = create_job(client)
    contact = add_contact(client)
    response = client.post(
        "/api/outreach/drafts", json={"job_id": job["id"], "contact_id": contact["id"]}
    )
    assert response.status_code == 422
    assert "verify" in response.json()["detail"].lower()


def test_draft_approval_and_explicit_send(client, monkeypatch):
    create_profile(client)
    job = create_job(client)
    contact = add_contact(client)
    draft = make_draft(client, job["id"], contact["id"])
    assert draft["status"] == "draft"
    assert "won't follow up" in draft["body"]
    assert "Acme Logistics" in draft["body"]
    assert draft["issues"] == []

    unapproved_send = client.post(
        f"/api/outreach/{draft['id']}/send",
        json={"confirm": True, "typed_confirmation": "SEND"},
    )
    assert unapproved_send.status_code == 409

    approved = client.post(f"/api/outreach/{draft['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    no_smtp = client.post(
        f"/api/outreach/{draft['id']}/send",
        json={"confirm": True, "typed_confirmation": "SEND"},
    )
    assert no_smtp.status_code == 422

    configure_smtp(client)
    not_confirmed = client.post(
        f"/api/outreach/{draft['id']}/send",
        json={"confirm": False, "typed_confirmation": "SEND"},
    )
    assert not_confirmed.status_code == 409
    assert "typed_confirmation" not in not_confirmed.text

    wrong_text = client.post(
        f"/api/outreach/{draft['id']}/send",
        json={"confirm": True, "typed_confirmation": "yes"},
    )
    assert wrong_text.status_code == 409

    sent_messages = []

    def fake_send(settings, password, **kwargs):
        sent_messages.append(kwargs)
        return "<message-id@example.com>"

    monkeypatch.setattr("app.services.outreach.sender.send_via_smtp", fake_send)
    sent = client.post(
        f"/api/outreach/{draft['id']}/send",
        json={"confirm": True, "typed_confirmation": "SEND"},
    )
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["status"] == "sent"
    assert body["message_id"] == "<message-id@example.com>"
    assert body["sent_at"] is not None
    assert sent_messages[0]["to_email"] == "founder@acme.example"
    assert "won't follow up" in sent_messages[0]["body"]

    assert client.delete(f"/api/outreach/{draft['id']}?confirm=DELETE").status_code == 409


def test_flagged_metric_blocks_approval_until_edited(client):
    create_profile(client)
    job = create_job(client)
    contact = add_contact(client)
    draft = make_draft(client, job["id"], contact["id"])

    edited = client.patch(
        f"/api/outreach/{draft['id']}",
        json={
            "body": draft["body"]
            + "\nI increased revenue by 250 percent and led a team of 99 engineers."
        },
    )
    assert edited.status_code == 200
    assert edited.json()["issues"]
    assert client.post(f"/api/outreach/{draft['id']}/approve").status_code == 422

    cleaned = client.patch(
        f"/api/outreach/{draft['id']}", json={"body": draft["body"]}
    )
    assert cleaned.json()["issues"] == []
    assert client.post(f"/api/outreach/{draft['id']}/approve").status_code == 200


def test_daily_limit_and_duplicate_protection(client, monkeypatch):
    create_profile(client)
    job_one = create_job(client)
    job_two = create_job(
        client,
        title="Data Engineer",
        company="Other Company",
        application_url="https://example.com/jobs/data-1",
    )
    contact_one = add_contact(client, email="one@acme.example")
    contact_two = client.post(
        "/api/outreach/contacts",
        json={"company": "Other Company", "email": "two@other.example", "name": "HR"},
    ).json()
    first = make_draft(client, job_one["id"], contact_one["id"])
    second = make_draft(client, job_two["id"], contact_two["id"])
    for draft in (first, second):
        assert client.post(f"/api/outreach/{draft['id']}/approve").status_code == 200

    configure_smtp(client, daily_limit=1)

    def fake_send(settings, password, **kwargs):
        return "<sent@example.com>"

    monkeypatch.setattr("app.services.outreach.sender.send_via_smtp", fake_send)
    assert (
        client.post(
            f"/api/outreach/{first['id']}/send",
            json={"confirm": True, "typed_confirmation": "SEND"},
        ).status_code
        == 200
    )
    limited = client.post(
        f"/api/outreach/{second['id']}/send",
        json={"confirm": True, "typed_confirmation": "SEND"},
    )
    assert limited.status_code == 409
    assert "limit" in limited.json()["detail"].lower()

    configure_smtp(client, daily_limit=10)
    duplicate = make_draft(client, job_one["id"], contact_one["id"])
    client.post(f"/api/outreach/{duplicate['id']}/approve")
    duplicate_send = client.post(
        f"/api/outreach/{duplicate['id']}/send",
        json={"confirm": True, "typed_confirmation": "SEND"},
    )
    assert duplicate_send.status_code == 409
    assert "already sent" in duplicate_send.json()["detail"].lower()


def test_smtp_test_endpoint(client, monkeypatch):
    configure_smtp(client)
    monkeypatch.setattr(
        "app.services.outreach.sender.test_connection", lambda db: (True, "smtp ok")
    )
    response = client.post("/api/outreach/settings/test")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "message": "smtp ok"}
