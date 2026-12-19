from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.timeutils import iso, utcnow
from app.db.models import AppSetting, Document, Job, SavedSearch
from app.services.activity import log_activity
from app.services.documents.generator import generate_for_job
from app.services.documents.grounding import content_to_text, validate_content
from app.schemas.document import DocumentContent
from app.services.exports.csv_export import export_after_batch
from app.services.jobs_service import fit_of
from app.services.matching.service import match_job
from app.services.profile_service import get_profile, profile_data

AUTOMATION_KEY = "automation_settings"
LAST_RESULT_KEY = "automation_last_result"

DEFAULT_EXCLUDED_TITLES = [
    "intern",
    "internship",
    "trainee",
    "apprentice",
    "animator",
    "sales",
    "marketing",
    "recruiter",
    "account executive",
    "office assistant",
    "category manager",
    "hr ",
    "people partner",
    "finance",
    "broker",
    "frontend",
    "front-end",
    "vue",
    "wordpress",
    "salesforce",
    "project manager",
    "product manager",
]

POSITIVE_TITLE = re.compile(
    r"\b(backend|back-end|python|fastapi|django|flask|machine learning|\bml\b|\bai\b|"
    r"llm|nlp|data engineer|data scientist|software|developer|engineer|platform|devops|"
    r"sre|full[- ]stack|api)\b",
    re.I,
)

DEFAULTS = {
    "enabled": False,
    "auto_shortlist": True,
    "auto_generate_documents": True,
    "auto_approve_clean_documents": False,
    "min_fit": 50,
    "allowed_eligibility": ["worldwide", "regional", "unknown"],
    "exclude_title_terms": DEFAULT_EXCLUDED_TITLES,
    "docs_per_batch": 3,
    "doc_kinds": ["cv", "cover_letter", "answers"],
    "keep_discovery_running": True,
    "interval_hours": 6,
    "jitter_minutes": 10,
}


def get_automation_settings(db: Session) -> dict:
    row = db.get(AppSetting, AUTOMATION_KEY)
    value = dict(DEFAULTS)
    if row and isinstance(row.value, dict):
        value.update(row.value)
    return value


def get_last_result(db: Session) -> dict:
    row = db.get(AppSetting, LAST_RESULT_KEY)
    return dict(row.value or {}) if row else {}


def save_automation_settings(db: Session, payload: dict) -> dict:
    value = get_automation_settings(db)
    for key in (
        "enabled",
        "auto_shortlist",
        "auto_generate_documents",
        "auto_approve_clean_documents",
        "keep_discovery_running",
    ):
        if key in payload and payload[key] is not None:
            value[key] = bool(payload[key])
    if payload.get("min_fit") is not None:
        value["min_fit"] = max(0, min(100, int(payload["min_fit"])))
    if payload.get("docs_per_batch") is not None:
        value["docs_per_batch"] = max(1, min(10, int(payload["docs_per_batch"])))
    if payload.get("interval_hours") is not None:
        value["interval_hours"] = max(1, min(168, int(payload["interval_hours"])))
    if payload.get("jitter_minutes") is not None:
        value["jitter_minutes"] = max(0, min(120, int(payload["jitter_minutes"])))
    if payload.get("allowed_eligibility") is not None:
        allowed = {"worldwide", "regional", "country_specific", "not_remote", "unknown"}
        value["allowed_eligibility"] = [
            item for item in payload["allowed_eligibility"] if item in allowed
        ] or ["worldwide", "unknown"]
    if payload.get("exclude_title_terms") is not None:
        value["exclude_title_terms"] = [
            str(item).strip().lower()[:60]
            for item in payload["exclude_title_terms"]
            if str(item).strip()
        ]
    if payload.get("doc_kinds") is not None:
        value["doc_kinds"] = [
            kind for kind in payload["doc_kinds"] if kind in {"cv", "cover_letter", "answers"}
        ] or ["cv"]
    row = db.get(AppSetting, AUTOMATION_KEY)
    if row is None:
        db.add(AppSetting(key=AUTOMATION_KEY, value=value))
    else:
        row.value = value
    db.commit()
    if value.get("keep_discovery_running"):
        _apply_schedules(db, value)
    return value


def _apply_schedules(db: Session, settings: dict) -> None:
    from app.services.discovery.runner import reschedule_search

    searches = db.scalars(select(SavedSearch).where(SavedSearch.enabled.is_(True))).all()
    for search in searches:
        search.schedule_enabled = True
        search.interval_hours = int(settings.get("interval_hours") or 6)
        search.jitter_minutes = int(settings.get("jitter_minutes") or 0)
        if search.next_run_at is None:
            reschedule_search(search, success=True)
    db.commit()


def role_relevance(job: Job, settings: dict) -> tuple[bool, str]:
    title = (job.title or "").lower()
    excluded = settings.get("exclude_title_terms") or DEFAULT_EXCLUDED_TITLES
    for term in excluded:
        if term and term in title:
            return False, f"excluded title term: {term}"
    if not POSITIVE_TITLE.search(title):
        return False, "title does not look like a target technical role"
    return True, "technical title matched"


REGION_ALIASES = ["eu", "europe", "emea", "eea", "european union"]


def _scope_matches_profile(scope: str, data) -> bool:
    profile_scope = " ".join(
        [
            data.location,
            data.work_authorization,
            " ".join(data.preferences.target_locations),
        ]
    ).lower()
    scope_lower = (scope or "").lower()
    for alias in REGION_ALIASES:
        if alias in scope_lower and alias in profile_scope:
            return True
    tokens = [
        token
        for token in re.findall(r"[a-z]{4,}", scope_lower)
        if token not in {"must", "located", "based", "work", "only", "authorized", "eligible", "right"}
    ]
    return any(token in profile_scope for token in tokens)


def eligibility_allowed(job: Job, settings: dict, data) -> tuple[bool, str]:
    status = job.global_remote_eligibility or "unknown"
    allowed = settings.get("allowed_eligibility") or ["worldwide", "unknown"]
    if status in allowed:
        return True, f"eligibility: {status}"
    if status == "country_specific":
        eligibility = job.eligibility or {}
        scope = " ".join([*(eligibility.get("countries") or []), *(eligibility.get("regions") or [])])
        if _scope_matches_profile(scope, data):
            return True, f"country-specific scope matches your profile: {scope[:120]}"
    return False, f"eligibility excluded: {status}"


async def run_autopilot(
    db: Session,
    *,
    source: str = "manual",
    doc_limit: int | None = None,
) -> dict:
    settings = get_automation_settings(db)
    if not settings.get("enabled"):
        return {"enabled": False, "skipped": "autopilot disabled"}

    profile_row = get_profile(db)
    data = profile_data(profile_row)
    if not profile_row.verified:
        return {"enabled": True, "skipped": "profile is not verified"}

    jobs = list(db.scalars(select(Job).order_by(Job.fit_score.desc().nullslast(), Job.id.desc())).all())
    shortlisted = 0
    skipped: list[str] = []
    errors: list[str] = []

    if settings.get("auto_shortlist"):
        for job in jobs:
            if job.status not in {"discovered", "analyzed"}:
                continue
            relevant, reason = role_relevance(job, settings)
            if not relevant:
                continue
            eligible, eligibility_reason = eligibility_allowed(job, settings, data)
            if not eligible:
                skipped.append(f"#{job.id} {job.title[:50]}: {eligibility_reason}")
                continue
            if job.fit_score is None:
                try:
                    await match_job(db, job, data, use_ai=False)
                except AppError as exc:
                    errors.append(f"#{job.id}: match failed: {exc.message}")
                    continue
            if job.fit_score is None or int(job.fit_score) < int(settings.get("min_fit") or 50):
                continue
            job.status = "shortlisted"
            job.raw = {
                **(job.raw or {}),
                "autopilot": {
                    "shortlisted_at": iso(utcnow()),
                    "reason": f"{reason}; {eligibility_reason}; fit {job.fit_score}",
                },
            }
            shortlisted += 1
        db.commit()
        if shortlisted:
            log_activity(
                db,
                "autopilot_shortlisted",
                f"Autopilot shortlisted {shortlisted} job(s) by fit, title relevance and eligibility.",
                meta={"shortlisted": shortlisted, "min_fit": settings.get("min_fit")},
            )

    generated: list[Document] = []
    pending_review = 0
    if settings.get("auto_generate_documents"):
        limit = max(1, min(10, int(doc_limit or settings.get("docs_per_batch") or 3)))
        candidates = db.scalars(
            select(Job)
            .where(Job.status == "shortlisted", Job.fit_score.is_not(None))
            .order_by(Job.fit_score.desc(), Job.id.desc())
        ).all()
        for job in candidates:
            if len(generated) >= limit:
                break
            existing = db.scalar(
                select(Document).where(Document.job_id == job.id).limit(1)
            )
            if existing is not None:
                continue
            try:
                documents = await generate_for_job(
                    db,
                    job,
                    kinds=settings.get("doc_kinds") or ["cv", "cover_letter", "answers"],
                    tone="professional",
                    length="concise",
                )
                generated.extend(documents)
                pending_review += sum(1 for doc in documents if doc.status == "draft")
            except Exception as exc:  # noqa: BLE001 - one job should not stop autopilot
                errors.append(f"#{job.id} documents: {type(exc).__name__}: {str(exc)[:120]}")

    auto_approved = 0
    ready_to_apply = 0
    if settings.get("auto_approve_clean_documents"):
        from app.services.documents.service import approve_document

        drafts = db.scalars(
            select(Document)
            .join(Job, Document.job_id == Job.id)
            .where(Document.status == "draft", Job.status == "shortlisted")
        ).all()
        for document in drafts:
            try:
                content = DocumentContent.model_validate(document.content or {})
                cleaned, issues = validate_content(content, data)
                document.content = cleaned.model_dump()
                document.text = content_to_text(cleaned)
                document.issues = issues
                db.commit()
            except Exception:  # noqa: BLE001
                issues = document.issues or []
            if issues:
                continue
            try:
                approve_document(db, document)
                auto_approved += 1
            except Exception:  # noqa: BLE001 - answers pending confirmation stay draft
                continue
        shortlisted_jobs = db.scalars(
            select(Job).where(Job.status == "shortlisted")
        ).all()
        for job in shortlisted_jobs:
            approved = {
                document.kind
                for document in (job.documents or [])
                if document.status == "approved"
            }
            if {"cv", "cover_letter"} <= approved:
                job.status = "ready_to_apply"
                ready_to_apply += 1
        db.commit()
        if auto_approved or ready_to_apply:
            log_activity(
                db,
                "autopilot_documents_approved",
                f"Autopilot approved {auto_approved} clean document(s) and marked "
                f"{ready_to_apply} job(s) ready to apply.",
                meta={"auto_approved": auto_approved, "ready_to_apply": ready_to_apply},
            )

    export_after_batch(db)
    result = {
        "enabled": True,
        "source": source,
        "shortlisted": shortlisted,
        "documents_generated": len(generated),
        "documents_pending_review": pending_review,
        "documents_auto_approved": auto_approved,
        "jobs_ready_to_apply": ready_to_apply,
        "skipped": skipped[:10],
        "errors": errors[:10],
        "ran_at": iso(utcnow()),
    }
    row = db.get(AppSetting, LAST_RESULT_KEY)
    if row is None:
        db.add(AppSetting(key=LAST_RESULT_KEY, value=result))
    else:
        row.value = result
    db.commit()
    log_activity(
        db,
        "autopilot_run",
        f"Autopilot shortlisted {shortlisted} job(s) and created "
        f"{len(generated)} draft document(s) for your review.",
        meta=result,
    )
    return result


def automation_status(db: Session) -> dict:
    from sqlalchemy import func

    return {
        "settings": get_automation_settings(db),
        "last_result": get_last_result(db),
        "shortlisted_jobs": int(
            db.scalar(select(func.count(Job.id)).where(Job.status == "shortlisted")) or 0
        ),
        "draft_documents": int(
            db.scalar(select(func.count(Document.id)).where(Document.status == "draft")) or 0
        ),
        "ready_to_apply": int(
            db.scalar(select(func.count(Job.id)).where(Job.status == "ready_to_apply")) or 0
        ),
    }
