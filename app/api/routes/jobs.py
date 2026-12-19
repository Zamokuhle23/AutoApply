from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404, require_verified_profile
from app.core.errors import AppError
from app.core.security import sanitize_filename, validate_upload_content
from app.db.session import get_db
from app.schemas.job import ImportSummary, JobCreate, JobOut, JobUpdate, UrlImportRequest
from app.services.activity import log_activity
from app.services.discovery.importers import parse_import_file
from app.services.discovery.sources import import_job_from_url
from app.services.job_parser import parse_job
from app.services.job_filters import (
    add_excluded_company,
    get_excluded_companies,
    remove_excluded_company,
)
from app.services.jobs_service import (
    create_job,
    list_jobs,
    requirements_of,
    serialize_job,
)
from app.services.matching.service import match_job
from app.services.profile_service import get_profile, profile_data

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def get_jobs(
    status: str | None = None,
    search: str | None = None,
    min_score: int | None = Query(None, ge=0, le=100),
    startup: bool | None = None,
    application_route: str | None = None,
    global_remote_eligibility: str | None = None,
    sort: str = Query("title_match"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    rows, total = list_jobs(
        db,
        status=status,
        search=search,
        min_score=min_score,
        startup=startup,
        application_route=application_route,
        global_remote_eligibility=global_remote_eligibility,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return {"items": [serialize_job(job) for job in rows], "total": total}


@router.post("", response_model=JobOut, status_code=201)
async def create_manual_job(
    payload: JobCreate,
    parse: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    job, created = create_job(db, payload.model_dump())
    if created:
        log_activity(
            db,
            "job_created",
            f"Added job '{job.title or job.company}' manually.",
            meta={"job_id": job.id},
        )
        await parse_job(db, job, use_ai=parse)
        from app.services.exports.csv_export import export_after_batch

        export_after_batch(db)
    return serialize_job(job)


@router.post("/import-url", response_model=JobOut)
async def create_job_from_url(
    payload: UrlImportRequest,
    parse: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    data = await import_job_from_url(payload.url)
    if payload.title:
        data["title"] = payload.title
    if payload.company:
        data["company"] = payload.company
    job, created = create_job(db, data)
    if created:
        log_activity(
            db,
            "job_imported",
            f"Imported job from URL: {payload.url[:300]}",
            meta={"job_id": job.id},
        )
        await parse_job(db, job, use_ai=parse)
        from app.services.exports.csv_export import export_after_batch

        export_after_batch(db)
    return serialize_job(job)


@router.post("/import", response_model=ImportSummary)
async def import_jobs_file(
    file: UploadFile = File(...),
    parse: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    filename = sanitize_filename(file.filename or "jobs.json")
    content = await file.read()
    validate_upload_content(filename, content)
    rows = parse_import_file(filename, content)
    imported = 0
    duplicates = 0
    errors: list[str] = []
    for index, row in enumerate(rows, start=1):
        try:
            job, created = create_job(db, row)
            if created:
                imported += 1
                await parse_job(db, job, use_ai=False)
            else:
                duplicates += 1
        except AppError as exc:
            errors.append(f"Row {index}: {exc.message}")
    log_activity(
        db,
        "jobs_imported",
        f"Imported {imported} job(s); {duplicates} duplicate(s) skipped.",
        meta={"imported": imported, "duplicates": duplicates, "errors": errors[:10]},
    )
    return {"imported": imported, "duplicates": duplicates, "errors": errors[:20]}


class CompanyExclusion(BaseModel):
    company: str


@router.get("/excluded-companies")
def list_excluded_companies(db: Session = Depends(get_db)) -> dict:
    return {"companies": get_excluded_companies(db)}


@router.post("/excluded-companies")
def exclude_company(payload: CompanyExclusion, db: Session = Depends(get_db)) -> dict:
    companies = add_excluded_company(db, payload.company)
    log_activity(
        db,
        "job_company_excluded",
        f"Excluded '{payload.company.strip()}' from the jobs list.",
        meta={"company": payload.company.strip()[:300]},
    )
    return {"companies": companies}


@router.delete("/excluded-companies")
def restore_company(
    company: str = Query(..., min_length=1), db: Session = Depends(get_db)
) -> dict:
    companies = remove_excluded_company(db, company)
    log_activity(
        db,
        "job_company_restored",
        f"Removed '{company.strip()}' from the job exclusion list.",
        meta={"company": company.strip()[:300]},
    )
    return {"companies": companies}


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db)) -> dict:
    return serialize_job(get_job_or_404(db, job_id))


@router.patch("/{job_id}", response_model=JobOut)
def update_job(job_id: int, payload: JobUpdate, db: Session = Depends(get_db)) -> dict:
    job = get_job_or_404(db, job_id)
    updates = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "status" in updates:
        from app.domain import JOB_STATUSES

        if updates["status"] not in JOB_STATUSES:
            raise AppError(f"Unknown job status '{updates['status']}'.")
    for field, value in updates.items():
        setattr(job, field, value)
    if any(field in updates for field in ("title", "company", "location")):
        from app.services.discovery.dedupe import dedupe_key

        job.dedupe_key = dedupe_key(job.company, job.title, job.location)
    if any(field in updates for field in ("description", "location", "work_mode")):
        from app.services.discovery.eligibility import extract_eligibility

        info = extract_eligibility(job.description, job.location, job.work_mode)
        job.eligibility = info
        job.global_remote_eligibility = info["status"]
    db.commit()
    db.refresh(job)
    return serialize_job(job)


@router.delete("/{job_id}")
def delete_job(
    job_id: int, confirm: str = Query(...), db: Session = Depends(get_db)
) -> dict:
    if confirm != "DELETE":
        raise AppError('Type "DELETE" to confirm deleting this job.')
    job = get_job_or_404(db, job_id)
    db.delete(job)
    db.commit()
    return {"deleted": True}


@router.post("/resolve-routes")
async def resolve_routes(
    limit: int = Query(10, ge=1, le=50), db: Session = Depends(get_db)
) -> dict:
    from app.services.discovery.route import resolve_pending_routes

    return await resolve_pending_routes(db, limit=limit)


class RouteApproval(BaseModel):
    application_url: str
    route: str = "APPLY_EXTERNALLY"
    provider: str = ""


@router.post("/{job_id}/route", response_model=JobOut)
def approve_route(job_id: int, payload: RouteApproval, db: Session = Depends(get_db)) -> dict:
    from urllib.parse import urlparse

    from app.core.timeutils import utcnow
    from app.services.discovery.route import provider_for_host

    job = get_job_or_404(db, job_id)
    url = payload.application_url.strip()
    if not url.startswith(("http://", "https://")):
        raise AppError("Application URL must start with http:// or https://.")
    if payload.route not in {"APPLY_EXTERNALLY", "QUICK_APPLY", "UNKNOWN"}:
        raise AppError("Route must be APPLY_EXTERNALLY, QUICK_APPLY or UNKNOWN.")
    job.external_apply_url = url
    job.application_url = url
    job.application_route = payload.route
    job.application_provider = payload.provider.strip() or (
        provider_for_host(urlparse(url).hostname or "") or "user approved"
    )
    job.application_route_evidence = "Application route approved manually by the user."
    job.route_resolution_status = (
        "resolved" if payload.route != "UNKNOWN" else "needs_review"
    )
    job.route_resolved_at = utcnow()
    db.commit()
    db.refresh(job)
    from app.services.exports.csv_export import export_after_batch

    export_after_batch(db)
    from app.services.activity import log_activity

    log_activity(
        db,
        "application_route_approved",
        f"Application route approved manually for job #{job.id}.",
        meta={"job_id": job.id, "route": job.application_route, "url": url[:500]},
    )
    return serialize_job(job)


@router.post("/{job_id}/resolve", response_model=JobOut)
async def resolve_job_application(job_id: int, db: Session = Depends(get_db)) -> dict:
    from app.services.discovery.route import resolve_job_route

    job = get_job_or_404(db, job_id)
    await resolve_job_route(db, job)
    from app.services.exports.csv_export import export_after_batch

    export_after_batch(db)
    return serialize_job(job)


@router.post("/{job_id}/parse", response_model=JobOut)
async def parse_job_endpoint(
    job_id: int,
    use_ai: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    job = get_job_or_404(db, job_id)
    if not job.description.strip():
        raise AppError("This job has no description to parse.")
    await parse_job(db, job, use_ai=use_ai)
    from app.services.exports.csv_export import export_after_batch

    export_after_batch(db)
    return serialize_job(job)


@router.post("/{job_id}/analyze", response_model=JobOut)
async def analyze_job_endpoint(
    job_id: int,
    use_ai: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    _, data = require_verified_profile(db)
    job = get_job_or_404(db, job_id)
    if not job.description.strip():
        raise AppError("This job has no description to analyze.")
    await parse_job(db, job, use_ai=use_ai)
    await match_job(db, job, data, use_ai=use_ai)
    return serialize_job(job)


@router.post("/{job_id}/refresh", response_model=JobOut)
async def refresh_job_endpoint(job_id: int, db: Session = Depends(get_db)) -> dict:
    job = get_job_or_404(db, job_id)
    if not job.application_url.startswith(("http://", "https://")):
        raise AppError("This job has no http(s) URL to refresh.")
    data = await import_job_from_url(job.application_url)
    from app.core.timeutils import utcnow

    if not job.description.strip() and data.get("description"):
        job.description = data["description"]
    if not job.title and data.get("title"):
        job.title = data["title"]
    if not job.company and data.get("company"):
        job.company = data["company"]
    if not job.location and data.get("location"):
        job.location = data["location"]
    job.last_checked = utcnow()
    db.commit()
    db.refresh(job)
    return serialize_job(job)


@router.get("/{job_id}/requirements")
def job_requirements(job_id: int, db: Session = Depends(get_db)) -> dict:
    return requirements_of(get_job_or_404(db, job_id)).model_dump()


@router.get("/{job_id}/fit")
def job_fit(job_id: int, db: Session = Depends(get_db)) -> dict:
    job = get_job_or_404(db, job_id)
    return {"score": job.fit_score, "fit": job.fit or {}, "profile_verified": get_profile(db).verified}
