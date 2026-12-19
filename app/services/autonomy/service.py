from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutils import iso, utcnow
from app.db.models import AppSetting, Application, Document, Job
from app.schemas.document import DocumentContent
from app.services.activity import log_activity
from app.services.applications.service import ensure_application
from app.services.browser.manager import BrowserSession, manager
from app.services.profile_service import get_profile, profile_data

AUTONOMY_KEY = "autonomy_settings"
LAST_RESULT_KEY = "autonomy_last_result"

DEFAULTS = {
    "auto_fill_applications": True,
    "auto_attach_approved_documents": True,
    "auto_submit_applications": False,
    "auto_accept_legal_declarations": False,
    "stop_on_captcha": True,
    "require_review_for_unknown_fields": True,
}


def get_autonomy_settings(db: Session) -> dict:
    row = db.get(AppSetting, AUTONOMY_KEY)
    value = dict(DEFAULTS)
    if row and isinstance(row.value, dict):
        value.update(row.value)
    return value


def save_autonomy_settings(db: Session, payload: dict) -> dict:
    value = get_autonomy_settings(db)
    for key in DEFAULTS:
        if key in payload and payload[key] is not None:
            value[key] = bool(payload[key])
    row = db.get(AppSetting, AUTONOMY_KEY)
    if row is None:
        db.add(AppSetting(key=AUTONOMY_KEY, value=value))
    else:
        row.value = value
    db.commit()
    log_activity(
        db,
        "autonomy_settings_updated",
        "Autonomy settings updated.",
        meta={
            "auto_submit": value["auto_submit_applications"],
            "auto_fill": value["auto_fill_applications"],
            "auto_accept_legal": value["auto_accept_legal_declarations"],
        },
    )
    return value


def get_last_result(db: Session) -> dict:
    row = db.get(AppSetting, LAST_RESULT_KEY)
    return dict(row.value or {}) if row else {}


def autonomy_status(db: Session) -> dict:
    return {
        "settings": get_autonomy_settings(db),
        "last_result": get_last_result(db),
        "ready_to_apply": int(
            db.scalar(select(func.count(Job.id)).where(Job.status == "ready_to_apply")) or 0
        ),
        "submitted": int(
            db.scalar(select(func.count(Application.id)).where(Application.applied_at.is_not(None)))
            or 0
        ),
        "needs_human": int(
            db.scalar(
                select(func.count(Application.id)).where(
                    Application.status == "application_started"
                )
            )
            or 0
        ),
    }


IN_PERSON_MARKERS = (
    "onsite",
    "on-site",
    "in person",
    "in-person",
    "in the office",
    "office-based",
    "days per week",
    "relocate",
    "hybrid",
)


def _remote_only(data) -> bool:
    modes = [mode.lower() for mode in data.preferences.work_modes]
    return "remote" in modes and "hybrid" not in modes and "on-site" not in modes


def _onsite_question(*label_groups) -> str | None:
    for labels in label_groups:
        for label in labels or []:
            lowered = str(label).lower()
            if any(marker in lowered for marker in IN_PERSON_MARKERS):
                return str(label)
    return None


def _remote_evidence(job: Job) -> bool:
    if (job.work_mode or "").lower() == "remote":
        return True
    eligibility = job.eligibility or {}
    if eligibility.get("global_evidence") and eligibility.get("status") in {"worldwide", "regional"}:
        return True
    text = f"{job.title} {job.location} {job.description}".lower()
    return any(
        marker in text
        for marker in ("fully remote", "remote role", "remote position", "work from anywhere", "telecommute")
    )


def _approved_answers(db: Session, job_id: int) -> list[dict]:
    answers: list[dict] = []
    for document in _approved_documents(db, job_id):
        if document.kind != "answers":
            continue
        try:
            content = DocumentContent.model_validate(document.content or {})
        except Exception:
            continue
        answers.extend(
            {"question": item.question, "answer": item.answer}
            for item in content.answers
            if item.answer and not item.needs_confirmation
        )
    return answers


def _approved_documents(db: Session, job_id: int) -> list[Document]:
    documents = list(
        db.scalars(
            select(Document).where(Document.job_id == job_id, Document.status == "approved")
        ).all()
    )
    return documents


def _save_result(db: Session, result: dict) -> None:
    row = db.get(AppSetting, LAST_RESULT_KEY)
    if row is None:
        db.add(AppSetting(key=LAST_RESULT_KEY, value=result))
    else:
        row.value = result
    db.commit()


async def run_autonomy(
    db: Session,
    *,
    limit: int = 1,
    headed: bool = True,
    job_id: int | None = None,
) -> dict:
    settings = get_autonomy_settings(db)
    profile_row = get_profile(db)
    data = profile_data(profile_row)
    if not profile_row.verified:
        return {"settings": settings, "error": "Profile is not verified.", "results": []}

    query = select(Job).where(Job.status == "ready_to_apply", Job.application_url != "")
    if job_id is not None:
        query = query.where(Job.id == job_id)
    jobs = list(
        db.scalars(query.order_by(Job.fit_score.desc().nullslast(), Job.id.desc()).limit(max(1, min(10, limit)))).all()
    )
    results: list[dict] = []
    submitted = 0
    paused = 0
    skipped = 0

    for job in jobs:
        if job.application_url.startswith(("http://", "https://")):
            if (
                job.route_resolution_status != "resolved"
                or job.application_route not in {"APPLY_EXTERNALLY", "QUICK_APPLY"}
            ):
                skipped += 1
                results.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "status": "skipped",
                        "message": (
                            "Application route is not resolved to an employer/ATS page; "
                            "resolve the route manually before autonomy can proceed."
                        ),
                    }
                )
                log_activity(
                    db,
                    "autonomy_skipped",
                    f"Autonomy skipped job #{job.id}: application route unresolved.",
                    level="warning",
                    meta={
                        "job_id": job.id,
                        "reason": "unresolved_route",
                        "route": job.application_route,
                        "route_status": job.route_resolution_status,
                    },
                )
                continue

        if _remote_only(data):
            eligibility = job.eligibility or {}
            in_person = eligibility.get("in_person_evidence") or []
            location_requirement = (job.requirements or {}).get("location_requirements", "")
            if not _remote_evidence(job):
                skipped += 1
                results.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "status": "skipped",
                        "message": "Remote-only preference: no remote evidence in this listing.",
                    }
                )
                log_activity(
                    db,
                    "autonomy_skipped",
                    f"Autonomy skipped job #{job.id}: no remote evidence.",
                    meta={"job_id": job.id, "reason": "no_remote_evidence"},
                )
                continue
            if in_person or _onsite_question([job.description, location_requirement]):
                skipped += 1
                results.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "status": "skipped",
                        "message": "Remote-only preference: role requires in-person/hybrid attendance.",
                    }
                )
                log_activity(
                    db,
                    "autonomy_skipped",
                    f"Autonomy skipped job #{job.id}: remote-only preference and role requires in-person attendance.",
                    level="warning",
                    meta={"job_id": job.id, "reason": "in_person"},
                )
                continue

        documents = _approved_documents(db, job.id)
        kinds = {document.kind for document in documents}
        if not {"cv", "cover_letter"} <= kinds:
            skipped += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "skipped",
                    "message": "CV and cover letter must both be approved before autonomy can proceed.",
                }
            )
            log_activity(
                db,
                "autonomy_skipped",
                f"Autonomy skipped job #{job.id}: approved CV and cover letter are required.",
                level="warning",
                meta={"job_id": job.id},
            )
            continue

        pending_session = next(
            (
                existing
                for existing in manager.sessions.values()
                if existing.job_id == job.id and existing.paused_reason
            ),
            None,
        )
        if pending_session is not None:
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "captcha_pending",
                    "message": "CAPTCHA pending in the queue; solve it and resume.",
                    "session_id": pending_session.id,
                }
            )
            continue

        for existing in list(manager.sessions.values()):
            if existing.job_id == job.id:
                await manager.close(existing)

        try:
            session = await manager.start(
                db, job=job, data=data, headed=headed, profile_key=f"job-{job.id}"
            )
        except Exception as exc:  # noqa: BLE001
            skipped += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "error",
                    "message": f"Browser could not start: {str(exc)[:180]}",
                }
            )
            continue

        session_id = session.id
        if session.paused_reason:
            if settings["stop_on_captcha"]:
                paused += 1
                results.append(
                    {
                        "job_id": job.id,
                        "title": job.title,
                        "status": "paused",
                        "message": session.paused_reason,
                        "session_id": session_id,
                    }
                )
                log_activity(
                    db,
                    "autonomy_paused",
                    f"Autonomy paused job #{job.id}: {session.paused_reason}",
                    level="warning",
                    meta={"job_id": job.id, "session_id": session_id, "reason": "captcha_or_login"},
                )
                break
            skipped += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "captcha_pending",
                    "message": (
                        "CAPTCHA/MFA detected. The session is queued; solve it and resume "
                        "to fill the rest automatically."
                    ),
                    "session_id": session_id,
                }
            )
            log_activity(
                db,
                "autonomy_captcha_queued",
                f"Autonomy queued job #{job.id} for manual CAPTCHA; batch continued.",
                level="warning",
                meta={"job_id": job.id, "session_id": session_id, "reason": "captcha_or_login"},
            )
            continue

        if not settings["auto_fill_applications"]:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "paused",
                    "message": "auto_fill_applications is disabled; the browser was opened for manual review.",
                    "session_id": session_id,
                }
            )
            break

        await manager.fill(
            db,
            session,
            data=data,
            documents=documents,
            answers=_approved_answers(db, job.id),
            attach_documents=settings["auto_attach_approved_documents"],
        )

        onsite_label = _onsite_question(
            session.unknown_required,
            session.unknown_optional,
            [item.get("label") for item in session.skipped],
        )
        if _remote_only(data) and onsite_label:
            skipped += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "skipped",
                    "message": (
                        "Remote-only preference: application asks for in-person attendance "
                        f"({onsite_label})."
                    ),
                    "session_id": session_id,
                }
            )
            log_activity(
                db,
                "autonomy_skipped",
                f"Autonomy skipped job #{job.id}: in-person question detected on the form.",
                meta={"job_id": job.id, "session_id": session_id, "reason": "in_person_question"},
            )
            await manager.close(session)
            continue

        if session.legal_blockers:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "needs_human",
                    "message": "Legal declaration, consent or background-check terms require your action.",
                    "session_id": session_id,
                    "legal_blockers": session.legal_blockers[:8],
                }
            )
            log_activity(
                db,
                "autonomy_paused",
                f"Autonomy paused job #{job.id}: legal/consent declaration requires the user.",
                level="warning",
                meta={
                    "job_id": job.id,
                    "session_id": session_id,
                    "reason": "legal_declaration",
                    "auto_accept_legal_preference": settings["auto_accept_legal_declarations"],
                },
            )
            break

        if not any(item.get("key") != "document" for item in session.filled):
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "paused",
                    "message": "No application fields were filled; refusing to submit this page.",
                    "session_id": session_id,
                }
            )
            log_activity(
                db,
                "autonomy_paused",
                f"Autonomy paused job #{job.id}: no application fields were filled.",
                level="warning",
                meta={"job_id": job.id, "session_id": session_id, "reason": "no_fields_filled"},
            )
            break

        if session.unknown_required or session.unfilled_required:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "paused",
                    "message": "Required fields are unknown; add facts to your profile or complete them manually.",
                    "session_id": session_id,
                    "unknown_required": session.unknown_required[:10],
                }
            )
            log_activity(
                db,
                "autonomy_paused",
                f"Autonomy paused job #{job.id}: unknown required fields.",
                level="warning",
                meta={"job_id": job.id, "session_id": session_id, "reason": "unknown_required"},
            )
            break

        if settings["require_review_for_unknown_fields"] and session.unknown_optional:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "paused",
                    "message": "Unknown optional fields need review before submission.",
                    "session_id": session_id,
                    "unknown_optional": session.unknown_optional[:10],
                }
            )
            break

        if not settings["auto_submit_applications"]:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "ready_for_review",
                    "message": "Filled successfully; auto-submit is disabled. Review and submit.",
                    "session_id": session_id,
                }
            )
            break

        try:
            submission = await manager.submit(
                db,
                session,
                confirm=True,
                typed_confirmation="SUBMIT",
                automated=True,
            )
        except Exception as exc:  # noqa: BLE001
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "paused",
                    "message": f"Automated submit stopped safely: {str(exc)[:180]}",
                    "session_id": session_id,
                }
            )
            break

        if submission.get("verified"):
            submitted += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "submitted",
                    "message": "Submitted automatically and success page observed.",
                    "session_id": session_id,
                }
            )
            await manager.close(session)
        else:
            paused += 1
            results.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "unverified",
                    "message": submission.get("message", "Submission could not be verified."),
                    "session_id": session_id,
                }
            )
            break

    result = {
        "settings": settings,
        "results": results,
        "attempted": len(results),
        "submitted": submitted,
        "paused": paused,
        "skipped": skipped,
        "ran_at": iso(utcnow()),
    }
    _save_result(db, result)
    log_activity(
        db,
        "autonomy_run",
        f"Autonomy processed {len(results)} application(s): {submitted} submitted, {paused} paused, {skipped} skipped.",
        meta={
            "submitted": submitted,
            "paused": paused,
            "skipped": skipped,
            "auto_submit": settings["auto_submit_applications"],
        },
    )
    return result


async def resume_after_captcha(db: Session, session_id: str) -> dict:
    settings = get_autonomy_settings(db)
    session = manager.require(session_id)
    checked = await manager.recheck(db, session)
    if session.paused_reason:
        return {
            "status": "paused",
            "session_id": session.id,
            "message": session.paused_reason,
        }
    job = db.get(Job, session.job_id)
    if job is None:
        return {"status": "error", "message": "Job not found."}
    profile_row = get_profile(db)
    data = profile_data(profile_row)
    documents = _approved_documents(db, job.id)
    if settings["auto_fill_applications"]:
        await manager.fill(
            db,
            session,
            data=data,
            documents=documents,
            answers=_approved_answers(db, job.id),
            attach_documents=settings["auto_attach_approved_documents"],
        )
    onsite_label = _onsite_question(
        session.unknown_required, session.unknown_optional, [item.get("label") for item in session.skipped]
    )
    if _remote_only(data) and onsite_label:
        await manager.close(session)
        return {
            "status": "skipped",
            "message": f"Remote-only preference: application asks for in-person attendance ({onsite_label}).",
        }
    if session.legal_blockers:
        return {
            "status": "needs_human",
            "session_id": session.id,
            "message": "Legal declaration or consent requires your action.",
            "legal_blockers": session.legal_blockers[:8],
        }
    if not any(item.get("key") != "document" for item in session.filled):
        return {
            "status": "paused",
            "session_id": session.id,
            "message": "No application fields were filled; refusing to submit.",
        }
    if session.unknown_required or session.unfilled_required:
        return {
            "status": "paused",
            "session_id": session.id,
            "message": "Required fields are still unknown.",
            "unknown_required": session.unknown_required[:10],
        }
    if settings["require_review_for_unknown_fields"] and session.unknown_optional:
        return {
            "status": "paused",
            "session_id": session.id,
            "message": "Unknown optional fields need review.",
            "unknown_optional": session.unknown_optional[:10],
        }
    if not settings["auto_submit_applications"]:
        return {
            "status": "ready_for_review",
            "session_id": session.id,
            "message": "CAPTCHA cleared and form filled; auto-submit is disabled.",
        }
    submission = await manager.submit(
        db, session, confirm=True, typed_confirmation="SUBMIT", automated=True
    )
    if submission.get("verified"):
        await manager.close(session)
        result = {
            "settings": settings,
            "results": [
                {
                    "job_id": job.id,
                    "title": job.title,
                    "status": "submitted",
                    "message": "Resumed after CAPTCHA and submitted successfully.",
                    "session_id": session_id,
                }
            ],
            "attempted": 1,
            "submitted": 1,
            "paused": 0,
            "skipped": 0,
            "ran_at": iso(utcnow()),
        }
        _save_result(db, result)
        log_activity(
            db,
            "autonomy_resumed_submitted",
            f"Autonomy resumed job #{job.id} after CAPTCHA and submitted.",
            meta={"job_id": job.id, "session_id": session_id},
        )
        return result["results"][0]
    return {
        "status": "unverified",
        "session_id": session.id,
        "message": submission.get("message", "Submission could not be verified."),
    }


def captcha_queue(db: Session) -> list[dict]:
    items: list[dict] = []
    for session in manager.sessions.values():
        reason = (session.paused_reason or "").lower()
        if not reason:
            continue
        if not any(
            marker in reason
            for marker in ("captcha", "verification", "sign in", "log in", "authentication")
        ):
            continue
        job = db.get(Job, session.job_id)
        items.append(
            {
                **session.summary(),
                "job_title": job.title if job else "",
                "company": job.company if job else "",
                "application_url": job.application_url if job else "",
            }
        )
    return items
