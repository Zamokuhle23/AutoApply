from __future__ import annotations

import csv
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.timeutils import iso
from app.db.models import Job

log = get_logger(__name__)

COLUMNS = [
    "job_id",
    "job_title",
    "title",
    "company",
    "description",
    "location",
    "remote_type",
    "worldwide_eligibility",
    "eligible_countries",
    "sponsorship_information",
    "global_remote_eligibility",
    "employment_type",
    "seniority",
    "salary_min",
    "salary_max",
    "salary_currency",
    "posted_at",
    "closing_at",
    "discovered_at",
    "source_name",
    "source",
    "source_job_url",
    "original_job_url",
    "canonical_job_url",
    "company_careers_url",
    "external_apply_url",
    "external_application_url",
    "application_route",
    "application_provider",
    "ats_provider",
    "application_route_evidence",
    "route_resolution_status",
    "URL_resolution_status",
    "date_posted",
    "date_discovered",
    "eligibility_evidence",
    "relevance_score",
    "match_score",
    "match_recommendation",
    "mandatory_gaps",
    "job_status",
    "last_checked_at",
]


def _money(value: float | None) -> str:
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def job_row(job: Job) -> dict[str, str]:
    fit = job.fit or {}
    missing = fit.get("missing_mandatory") or []
    eligibility = job.eligibility or {}
    eligibility_evidence = " | ".join(
        str(value)
        for value in [
            *(eligibility.get("global_evidence") or []),
            *(eligibility.get("restriction_evidence") or []),
            *(eligibility.get("notes") or []),
        ]
        if value
    )
    return {
        "job_id": str(job.id),
        "job_title": job.title or "",
        "title": job.title or "",
        "company": job.company or "",
        "description": job.description or "",
        "location": job.location or "",
        "remote_type": job.work_mode or "",
        "worldwide_eligibility": job.global_remote_eligibility or "unknown",
        "eligible_countries": "; ".join(str(value) for value in eligibility.get("countries", [])),
        "sponsorship_information": eligibility.get("sponsorship") or "",
        "global_remote_eligibility": job.global_remote_eligibility or "unknown",
        "employment_type": job.employment_type or "",
        "seniority": job.seniority or "",
        "salary_min": _money(job.salary_min),
        "salary_max": _money(job.salary_max),
        "salary_currency": job.currency or "",
        "posted_at": job.posted_date or "",
        "closing_at": job.closing_date or "",
        "discovered_at": iso(job.first_discovered) or "",
        "source_name": job.source or "",
        "source": job.source or "",
        "source_job_url": job.listing_url or job.application_url or "",
        "original_job_url": job.listing_url or job.application_url or "",
        "canonical_job_url": job.canonical_url or job.application_url or "",
        "company_careers_url": job.company_careers_url or "",
        "external_apply_url": job.external_apply_url or "",
        "external_application_url": job.external_apply_url or "",
        "application_route": job.application_route or "UNKNOWN",
        "application_provider": job.application_provider or "",
        "ats_provider": job.application_provider or "",
        "application_route_evidence": job.application_route_evidence or "",
        "route_resolution_status": job.route_resolution_status or "unresolved",
        "URL_resolution_status": job.route_resolution_status or "unresolved",
        "date_posted": job.posted_date or "",
        "date_discovered": iso(job.first_discovered) or "",
        "eligibility_evidence": eligibility_evidence,
        "relevance_score": "" if job.fit_score is None else str(job.fit_score),
        "match_score": "" if job.fit_score is None else str(job.fit_score),
        "match_recommendation": fit.get("recommendation") or "",
        "mandatory_gaps": " | ".join(str(item) for item in missing),
        "job_status": job.status or "",
        "last_checked_at": iso(job.last_checked) or "",
    }


def _atomic_write(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in COLUMNS})
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def write_jobs_csv(
    db: Session, *, path: Path | None = None, snapshot: bool = False
) -> dict:
    settings = get_settings()
    target = path or settings.jobs_csv_file
    jobs = db.scalars(select(Job).order_by(Job.id)).all()
    rows = [job_row(job) for job in jobs]
    # Upsert semantics: one row per stable local job identity, rebuilt atomically.
    unique: dict[str, dict[str, str]] = {}
    for row in rows:
        identity = row["job_id"] or row["canonical_job_url"] or row["source_job_url"]
        unique[identity] = row
    rows = list(unique.values())
    _atomic_write(target, rows)
    snapshot_path = None
    if snapshot:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")[:-3]
        snapshot_path = target.parent / f"jobs-{stamp}.csv"
        _atomic_write(snapshot_path, rows)
    return {
        "path": str(target),
        "snapshot": str(snapshot_path) if snapshot_path else None,
        "rows": len(rows),
    }


def export_after_batch(db: Session) -> None:
    try:
        write_jobs_csv(db)
    except Exception as exc:  # noqa: BLE001 - never fail discovery because of export
        log.warning("Automatic CSV export failed: %s", exc)
