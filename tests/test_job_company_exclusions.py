from __future__ import annotations

from tests.conftest import create_job


def test_company_exclusion_is_saved_and_restorable(client):
    acme = create_job(
        client,
        title="Backend Engineer",
        company="Acme Robotics",
        application_url="https://example.com/jobs/acme",
    )
    other = create_job(
        client,
        title="ML Engineer",
        company="Other AI",
        application_url="https://example.com/jobs/other",
    )

    listed = client.get("/api/jobs")
    assert listed.status_code == 200
    assert listed.json()["total"] == 2

    excluded = client.post(
        "/api/jobs/excluded-companies", json={"company": "acme robotics"}
    )
    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["companies"] == ["Acme Robotics"]

    filtered = client.get("/api/jobs").json()
    assert filtered["total"] == 1
    assert [job["id"] for job in filtered["items"]] == [other["id"]]

    current = client.get("/api/jobs/excluded-companies").json()
    assert current["companies"] == ["Acme Robotics"]

    restored = client.delete(
        "/api/jobs/excluded-companies?company=Acme%20Robotics"
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["companies"] == []

    visible = client.get("/api/jobs").json()
    assert visible["total"] == 2
    assert {job["id"] for job in visible["items"]} == {acme["id"], other["id"]}


def test_jobs_default_sort_is_target_title_match(client):
    customer = create_job(
        client,
        title="Customer Engineer (Pre-sales)",
        company="Cloud Co",
        application_url="https://example.com/jobs/customer",
    )
    python = create_job(
        client,
        title="Python Engineer",
        company="Python Co",
        application_url="https://example.com/jobs/python",
    )
    edge = create_job(
        client,
        title="Software Engineer - Edge AI",
        company="Edge Co",
        application_url="https://example.com/jobs/edge",
    )

    items = client.get("/api/jobs").json()["items"]
    ids = [job["id"] for job in items]
    assert ids.index(python["id"]) < ids.index(edge["id"]) < ids.index(customer["id"])
