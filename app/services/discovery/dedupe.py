from __future__ import annotations

from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.services import textutils


def dedupe_key(company: str, title: str, location: str) -> str:
    return "|".join(
        textutils.compact_key(part) for part in (company or "", title or "", location or "")
    )


def find_duplicate(
    db: Session,
    *,
    source: str,
    source_job_id: str | None,
    canonical_url: str | None,
    company: str,
    title: str,
    location: str,
    exclude_id: int | None = None,
) -> Job | None:
    if source and source_job_id:
        existing = db.scalar(
            select(Job).where(Job.source == source, Job.source_job_id == source_job_id)
        )
        if existing and existing.id != exclude_id:
            return existing
    if canonical_url:
        existing = db.scalar(select(Job).where(Job.canonical_url == canonical_url))
        if existing and existing.id != exclude_id:
            return existing
    key = dedupe_key(company, title, location)
    if not key.strip("|"):
        return None
    candidate = db.scalar(select(Job).where(Job.dedupe_key == key))
    if candidate and candidate.id != exclude_id:
        return candidate
    probe = f"{textutils.compact_key(company)}{textutils.compact_key(title)}{textutils.compact_key(location)}"
    if len(probe) < 8:
        return None
    probe_company = textutils.compact_key(company)
    probe_title = textutils.compact_key(title)
    for row in db.scalars(select(Job)).all():
        if row.id == exclude_id:
            continue
        if probe_company and row.company:
            other_company = textutils.compact_key(row.company)
            company_ratio = SequenceMatcher(None, probe_company, other_company).ratio()
            contained = (
                len(probe_company) >= 4
                and len(other_company) >= 4
                and (probe_company in other_company or other_company in probe_company)
            )
            if company_ratio < 0.9 and not contained:
                continue
        if probe_title and row.title:
            if SequenceMatcher(None, probe_title, textutils.compact_key(row.title)).ratio() < 0.8:
                continue
        other = f"{textutils.compact_key(row.company)}{textutils.compact_key(row.title)}{textutils.compact_key(row.location)}"
        if SequenceMatcher(None, probe, other).ratio() >= 0.9:
            return row
        probe_location = textutils.compact_key(location)
        other_location = textutils.compact_key(row.location or "")
        location_match = (
            not probe_location
            or not other_location
            or probe_location in other_location
            or other_location in probe_location
            or SequenceMatcher(None, probe_location, other_location).ratio() >= 0.75
        )
        if location_match:
            return row
    return None
