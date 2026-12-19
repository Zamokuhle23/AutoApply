from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.core.timeutils import iso, utcnow
from app.db.models import Application, Document, Job
from app.domain import JOB_STATUSES
from app.schemas.job import JobRequirements, MatchResult
from app.services import textutils
from app.services.discovery.criteria import TARGET_TITLES, target_title_score
from app.services.discovery.dedupe import dedupe_key, find_duplicate
from app.services.discovery.eligibility import extract_eligibility
from app.services.job_filters import get_excluded_companies
from app.services.discovery.route import classify_route, is_ats
from app.services.discovery.sources import canonicalize_url


def _merge_missing(job: Job, payload: dict) -> None:
    for field in (
        "title", "company", "location", "employment_type", "description", "application_url",
        "source_job_id", "posted_date", "closing_date", "currency",
    ):
        if not getattr(job, field) and payload.get(field):
            setattr(job, field, payload[field])
    for field in ("salary_min", "salary_max"):
        if getattr(job, field) is None and payload.get(field) is not None:
            setattr(job, field, payload[field])
    if job.work_mode in ("", "unknown") and payload.get("work_mode"):
        job.work_mode = payload["work_mode"]
    if not job.external_apply_url and payload.get("external_apply_url"):
        external = str(payload["external_apply_url"])
        if external.startswith(("http://", "https://")):
            job.external_apply_url = external
            job.application_url = external
    job.last_checked = utcnow()


def create_job(
    db: Session, payload: dict, *, check_duplicates: bool = True, merge: bool = True
) -> tuple[Job, bool]:
    title = textutils.normalize_ws(str(payload.get("title") or ""))[:300]
    company = textutils.normalize_ws(str(payload.get("company") or ""))[:300]
    location = textutils.normalize_ws(str(payload.get("location") or ""))[:300]
    if not title and not company:
        raise ValidationFailure("A job needs at least a title or a company.")
    application_url = str(payload.get("application_url") or payload.get("url") or "")
    canonical = canonicalize_url(application_url) if application_url else None
    source = str(payload.get("source") or "manual")
    source_job_id = str(payload["source_job_id"]) if payload.get("source_job_id") else None

    if check_duplicates:
        duplicate = find_duplicate(
            db,
            source=source,
            source_job_id=source_job_id,
            canonical_url=canonical,
            company=company,
            title=title,
            location=location,
        )
        if duplicate is not None:
            if merge:
                _merge_missing(duplicate, payload)
                db.commit()
                db.refresh(duplicate)
            return duplicate, False

    description = str(payload.get("description") or "")
    work_mode = payload.get("work_mode") or textutils.detect_work_mode(description[:4000], location)
    if work_mode not in {"remote", "hybrid", "on-site", "unknown"}:
        work_mode = "unknown"
    eligibility = extract_eligibility(description, location, work_mode)
    external = payload.get("external_apply_url") or None
    if external and not str(external).startswith(("http://", "https://")):
        external = None
    route, provider, route_evidence = classify_route(
        application_url, external, source=source, raw=payload.get("raw") or {}
    )
    job = Job(
        title=title,
        company=company,
        location=location,
        work_mode=work_mode,
        employment_type=str(payload.get("employment_type") or ""),
        salary_min=payload.get("salary_min"),
        salary_max=payload.get("salary_max"),
        currency=str(payload.get("currency") or ""),
        description=description,
        application_url=external or application_url,
        listing_url=application_url,
        external_apply_url=external,
        application_route=route,
        application_provider=provider,
        application_route_evidence=route_evidence,
        route_resolution_status="resolved" if is_ats(application_url) else "unresolved",
        global_remote_eligibility=eligibility["status"],
        eligibility=eligibility,
        seniority=textutils.detect_seniority(title),
        source=source,
        source_job_id=source_job_id,
        posted_date=payload.get("posted_date"),
        closing_date=payload.get("closing_date"),
        raw=payload.get("raw") or {},
        requirements={},
        fit={},
        status="discovered",
        dedupe_key=dedupe_key(company, title, location),
        canonical_url=canonical,
        last_checked=utcnow() if application_url else None,
        first_discovered=utcnow(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job, True


def requirements_of(job: Job) -> JobRequirements:
    try:
        return JobRequirements.model_validate(job.requirements or {})
    except Exception:
        return JobRequirements()


def fit_of(job: Job) -> MatchResult:
    try:
        return MatchResult.model_validate(job.fit or {})
    except Exception:
        return MatchResult()


def serialize_job(job: Job, *, include_description: bool = True) -> dict:
    return {
        "id": job.id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "work_mode": job.work_mode,
        "employment_type": job.employment_type,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "currency": job.currency,
        "description": job.description if include_description else "",
        "application_url": job.application_url,
        "source": job.source,
        "source_job_id": job.source_job_id,
        "posted_date": job.posted_date,
        "closing_date": job.closing_date,
        "requirements": requirements_of(job).model_dump(),
        "fit": fit_of(job).model_dump(),
        "fit_score": job.fit_score,
        "status": job.status,
        "user_notes": job.user_notes,
        "canonical_url": job.canonical_url,
        "listing_url": job.listing_url or job.application_url,
        "company_careers_url": job.company_careers_url,
        "external_apply_url": job.external_apply_url,
        "application_route": job.application_route,
        "application_provider": job.application_provider,
        "application_route_evidence": job.application_route_evidence,
        "route_resolution_status": job.route_resolution_status,
        "redirect_chain": job.redirect_chain or [],
        "route_resolved_at": iso(job.route_resolved_at),
        "global_remote_eligibility": job.global_remote_eligibility,
        "eligibility": job.eligibility or {},
        "seniority": job.seniority,
        "saved_search_id": job.saved_search_id,
        "startup": bool(job.startup),
        "funding_round": job.funding_round,
        "funding_date": job.funding_date,
        "company_domain": job.company_domain,
        "first_discovered": iso(job.first_discovered),
        "last_checked": iso(job.last_checked),
        "updated_at": iso(job.updated_at),
        "document_count": len(job.documents or []),
        "application_id": job.application.id if job.application else None,
    }


def list_jobs(
    db: Session,
    *,
    status: str | None = None,
    search: str | None = None,
    min_score: int | None = None,
    startup: bool | None = None,
    application_route: str | None = None,
    global_remote_eligibility: str | None = None,
    sort: str = "title_match",
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Job], int]:
    query = select(Job)
    if status:
        query = query.where(Job.status == status)
    if startup is not None:
        query = query.where(Job.startup.is_(startup))
    if application_route:
        query = query.where(Job.application_route == application_route)
    if global_remote_eligibility:
        query = query.where(Job.global_remote_eligibility == global_remote_eligibility)
    if min_score is not None:
        query = query.where(Job.fit_score.is_not(None), Job.fit_score >= min_score)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                Job.title.ilike(pattern),
                Job.company.ilike(pattern),
                Job.location.ilike(pattern),
                Job.description.ilike(pattern),
            )
        )
    excluded = get_excluded_companies(db)
    if excluded:
        query = query.where(
            func.lower(Job.company).notin_([company.lower() for company in excluded])
        )
    if sort == "title_match":
        from app.services.profile_service import get_profile, profile_data

        targets = profile_data(get_profile(db)).preferences.target_titles or TARGET_TITLES
        rows = list(db.scalars(query.order_by(Job.id.desc()).limit(5000)).all())
        rows.sort(
            key=lambda job: (
                -target_title_score(job.title, targets),
                -(job.fit_score if job.fit_score is not None else -1),
                -job.id,
            )
        )
        return rows[max(0, offset) : max(0, offset) + min(500, max(1, limit))], len(rows)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    if sort == "newest":
        ordered = query.order_by(Job.id.desc())
    else:
        ordered = query.order_by(Job.fit_score.is_(None), Job.fit_score.desc(), Job.id.desc())
    rows = db.scalars(
        ordered.offset(max(0, offset)).limit(min(500, max(1, limit)))
    ).all()
    return list(rows), int(total)


def set_job_status(db: Session, job: Job, status: str) -> Job:
    if status not in JOB_STATUSES:
        raise ValidationFailure(f"Unknown job status '{status}'.")
    job.status = status
    job.updated_at = utcnow()
    db.commit()
    db.refresh(job)
    return job


def dashboard_counts(db: Session) -> dict[str, int]:
    def count_jobs(*conditions) -> int:
        return int(db.scalar(select(func.count(Job.id)).where(*conditions)) or 0)

    strong = count_jobs(Job.fit_score.is_not(None), Job.fit_score >= 75)
    return {
        "jobs_discovered": count_jobs(),
        "jobs_analyzed": count_jobs(Job.fit_score.is_not(None)),
        "strong_matches": strong,
        "shortlisted": count_jobs(Job.status == "shortlisted"),
        "applications_in_progress": int(
            db.scalar(
                select(func.count(Application.id)).where(
                    Application.status.in_(["application_started", "assessment", "interview"])
                )
            )
            or 0
        ),
        "applications_submitted": int(
            db.scalar(select(func.count(Application.id)).where(Application.applied_at.is_not(None))) or 0
        ),
        "interviews": int(db.scalar(select(func.count(Application.id)).where(Application.status == "interview")) or 0),
        "offers": int(db.scalar(select(func.count(Application.id)).where(Application.status == "offer")) or 0),
        "documents": int(db.scalar(select(func.count(Document.id))) or 0),
        "drafts_awaiting_review": int(
            db.scalar(select(func.count(Document.id)).where(Document.status == "draft")) or 0
        ),
    }
