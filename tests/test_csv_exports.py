from __future__ import annotations

import csv
from pathlib import Path

from app.core.config import get_settings
from app.services.discovery.sources import canonicalize_url
from app.services.exports.csv_export import COLUMNS, write_jobs_csv
from app.services.jobs_service import create_job
from tests.conftest import create_profile


def _make_job(db, **overrides):
    payload = {
        "title": "Backend Engineer",
        "company": "Acme",
        "location": "Berlin",
        "work_mode": "remote",
        "description": "Remote worldwide. Python.",
        "application_url": "https://example.com/jobs/1",
        "source": "remotive",
        "source_job_id": "1",
    }
    payload.update(overrides)
    job, _ = create_job(db, payload)
    return job


def test_csv_export_columns_unicode_and_quoting(db):
    job = _make_job(
        db,
        title='Senior "Python", Backend Engineer',
        company="Zürich Labs, Inc.",
        location="Berlin\nGermany",
        description="Remote worldwide — build APIs. café.",
        salary_min=120000,
        salary_max=150000,
        currency="EUR",
        posted_date="2026-01-01",
        closing_date="2026-02-01",
    )
    job.application_route = "APPLY_EXTERNALLY"
    job.application_provider = "Greenhouse"
    job.application_route_evidence = "Line one, with \"quotes\"\nLine two with commas, and café."
    job.external_apply_url = "https://boards.greenhouse.io/acme/jobs/1"
    job.company_careers_url = "https://boards.greenhouse.io/acme"
    job.route_resolution_status = "resolved"
    job.global_remote_eligibility = "worldwide"
    job.seniority = "senior"
    job.fit_score = 82
    job.fit = {
        "recommendation": "strong_match",
        "missing_mandatory": ["Kubernetes", "Terraform"],
    }
    db.commit()

    empty = _make_job(
        db,
        title="Data Engineer",
        company="Other Co",
        location="Remote",
        application_url="https://example.com/jobs/2",
        source_job_id="2",
    )
    assert empty.salary_min is None
    db.commit()

    settings = get_settings()
    result = write_jobs_csv(db)
    path = Path(result["path"])
    assert path == settings.jobs_csv_file
    assert result["rows"] == 2
    assert not path.with_suffix(".csv.tmp").exists()

    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == COLUMNS
        rows = {row["job_id"]: row for row in reader}
    first = rows[str(job.id)]
    assert first["title"] == 'Senior "Python", Backend Engineer'
    assert first["company"] == "Zürich Labs, Inc."
    assert first["location"] == "Berlin Germany"
    assert first["global_remote_eligibility"] == "worldwide"
    assert first["application_route"] == "APPLY_EXTERNALLY"
    assert first["application_provider"] == "Greenhouse"
    assert "\n" in first["application_route_evidence"]
    assert "café" in first["application_route_evidence"]
    assert first["external_apply_url"] == "https://boards.greenhouse.io/acme/jobs/1"
    assert first["match_score"] == "82"
    assert first["mandatory_gaps"] == "Kubernetes | Terraform"
    assert first["salary_min"] == "120000"
    assert first["salary_currency"] == "EUR"

    second = rows[str(empty.id)]
    assert second["salary_min"] == ""
    assert second["salary_max"] == ""
    assert second["application_route"] in {"UNKNOWN", "APPLY_EXTERNALLY"}
    assert second["mandatory_gaps"] == ""


def test_csv_export_upserts_without_duplicates(db):
    job = _make_job(db)
    write_jobs_csv(db)
    job.title = "Staff Backend Engineer"
    job.fit_score = 91
    job.status = "shortlisted"
    db.commit()
    extra = _make_job(
        db,
        title="ML Engineer",
        company="ML Co",
        location="Remote",
        application_url="https://example.com/jobs/ml-1",
        source_job_id="ml-1",
    )
    db.commit()

    result = write_jobs_csv(db)
    with Path(result["path"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert result["rows"] == 2
    assert len(rows) == 2
    assert len({row["job_id"] for row in rows}) == 2
    updated = next(row for row in rows if row["job_id"] == str(job.id))
    assert updated["title"] == "Staff Backend Engineer"
    assert updated["match_score"] == "91"
    assert updated["job_status"] == "shortlisted"
    assert any(row["job_id"] == str(extra.id) for row in rows)


def test_csv_snapshot_and_api_download(client, db):
    _make_job(db)
    snapshot = write_jobs_csv(db, snapshot=True)
    assert snapshot["snapshot"]
    snapshot_path = Path(snapshot["snapshot"])
    assert snapshot_path.exists()
    assert snapshot_path.name.startswith("jobs-")

    download = client.get("/api/exports/jobs.csv")
    assert download.status_code == 200
    assert "text/csv" in download.headers["content-type"]
    assert download.content.decode("utf-8").startswith("job_id,job_title,title,company")

    created = client.post("/api/exports/jobs/snapshot")
    assert created.status_code == 200
    assert Path(created.json()["snapshot"]).exists()

    listing = client.get("/api/exports/jobs/snapshots").json()["snapshots"]
    assert Path(created.json()["snapshot"]).name in listing


def test_csv_export_runs_automatically_after_discovery(client, monkeypatch):
    create_profile(client)
    created = client.post(
        "/api/discovery/searches",
        json={"name": "CSV auto", "sources": ["remotive"]},
    )
    assert created.status_code == 201, created.text

    async def fake_run_source(name, criteria, http, watchlist=None):
        return [
            {
                "title": "Python Engineer",
                "company": "CSV Co",
                "location": "Remote",
                "work_mode": "remote",
                "employment_type": "full_time",
                "description": "Python remote worldwide",
                "application_url": "https://example.com/jobs/csv-auto",
                "source": "remotive",
                "source_job_id": "csv-auto",
                "posted_date": None,
                "salary_min": None,
                "salary_max": None,
                "currency": "",
                "raw": {},
            }
        ]

    monkeypatch.setattr("app.services.discovery.runner.run_source", fake_run_source)
    run = client.post(f"/api/discovery/searches/{created.json()['id']}/run")
    assert run.status_code == 200, run.text
    path = get_settings().jobs_csv_file
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "Python Engineer" in content
    assert "remote" in content
