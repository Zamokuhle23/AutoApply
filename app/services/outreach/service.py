from __future__ import annotations

import asyncio
import json
from datetime import date

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import OUTREACH_SYSTEM, OUTREACH_USER, PROMPT_VERSIONS
from app.ai.router import AIRouter
from app.core.errors import (
    NotFoundError,
    ProviderError,
    UnsafeOperation,
    ValidationFailure,
)
from app.core.logging import get_logger
from app.core.security import secret_store, wrap_untrusted
from app.core.timeutils import iso, utcnow
from app.db.models import Contact, Job, Outreach
from app.services import textutils
from app.services.activity import log_activity
from app.services.documents.grounding import unsupported_metrics
from app.services.jobs_service import requirements_of
from app.services.outreach import sender
from app.services.profile_service import get_profile, profile_data

log = get_logger(__name__)

OPT_OUT = "If this isn't relevant, just reply \u201cno\u201d and I won't follow up."


class EmailDraft(BaseModel):
    subject: str = ""
    body: str = ""


def _job_summary(db: Session, job: Job) -> dict:
    reqs = requirements_of(job)
    return {
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "work_mode": job.work_mode,
        "startup": bool(job.startup),
        "funding_round": job.funding_round,
        "funding_date": job.funding_date,
        "skills": reqs.technical_skills[:10],
        "mandatory": reqs.mandatory_requirements[:8],
        "description_excerpt": (job.description or "")[:2500],
    }


def _heuristic_draft(data, job: Job, contact: Contact, tone: str, angle: str) -> EmailDraft:
    name = data.full_name or "A candidate"
    role = data.headline.strip() or (data.experience[0].title if data.experience else "engineer")
    reqs = requirements_of(job)
    target = {textutils.compact_key(skill) for skill in reqs.technical_skills}
    matched = [
        skill.name
        for skill in data.skills
        if skill.name and textutils.compact_key(skill.name) in target
    ][:4]
    evidence = ""
    if data.experience:
        items = data.experience[0].achievements or data.experience[0].responsibilities
        if items:
            evidence = items[0].rstrip(".")
    parts = [
        f"Hi {contact.name.strip() or 'there'},",
        "",
        (
            f"I'm {name}, {role}. I saw that {job.company} is hiring a "
            f"{job.title or 'role'} and wanted to reach out directly."
        ),
    ]
    if matched:
        parts.append(
            "My background includes " + ", ".join(matched) + "."
            + (f" For example: {evidence}." if evidence else "")
        )
    elif evidence:
        parts.append(f"Relevant experience: {evidence}.")
    if job.startup and job.funding_round:
        parts.append(
            f"Congratulations on the {job.funding_round} \u2014 I'd be glad to help the team "
            "build on that momentum."
        )
    if angle.strip():
        parts.append(angle.strip()[:400])
    parts.extend(
        [
            "",
            (
                "Would you be open to a short conversation about where I could contribute?"
                if tone != "direct"
                else "Open to a 15-minute conversation about where I could help?"
            ),
            "",
            OPT_OUT,
            "",
            "Best,",
            name,
        ]
    )
    for link in (data.linkedin, data.github, data.portfolio):
        if link:
            parts.append(link)
    subject = f"Quick question about {job.title or 'the role'} at {job.company}".strip()
    body = "\n".join(parts).strip()
    return EmailDraft(subject=subject[:300], body=body[:6000])


async def generate_draft(
    db: Session,
    *,
    job: Job,
    contact: Contact,
    tone: str = "professional",
    angle: str = "",
) -> Outreach:
    profile_row = get_profile(db)
    if not profile_row.verified:
        raise ValidationFailure("Verify your candidate profile before drafting outreach.")
    data = profile_data(profile_row)
    provider_name = None
    model = None
    note = ""
    draft: EmailDraft | None = None
    router = AIRouter(db)
    if router.available("outreach_email"):
        messages = [
            {"role": "system", "content": OUTREACH_SYSTEM},
            {
                "role": "user",
                "content": OUTREACH_USER.format(
                    profile=json.dumps(data.model_dump(), ensure_ascii=False)[:20000],
                    job=wrap_untrusted(
                        "job_and_company",
                        json.dumps(_job_summary(db, job), ensure_ascii=False),
                        max_chars=10000,
                    ),
                    contact_name=contact.name or "unknown",
                    contact_role=contact.role or "unknown",
                    tone=tone,
                    angle=(angle or "none")[:500],
                ),
            },
        ]
        try:
            draft, provider = await router.generate_structured(
                "outreach_email", messages, EmailDraft, temperature=0.3
            )
            provider_name = provider.name
            model = provider.model
        except ProviderError as exc:
            note = f"AI drafting unavailable ({exc.message}); heuristic draft created."
            log_activity(
                db,
                "outreach_draft_fallback",
                note,
                level="warning",
                meta={"job_id": job.id, "error": exc.code},
            )
    if draft is None:
        draft = _heuristic_draft(data, job, contact, tone, angle)
    subject = textutils.normalize_ws(draft.subject)[:300] or f"Quick question about {job.title}"
    body = (draft.body or "").strip()
    if OPT_OUT not in body:
        body = f"{body}\n\n{OPT_OUT}".strip()
    body = body[:6000]
    issues = unsupported_metrics(f"{subject}\n{body}", data)
    outreach = Outreach(
        job_id=job.id,
        contact_id=contact.id,
        company=job.company or contact.company,
        contact_name=contact.name,
        contact_email=contact.email,
        subject=subject,
        body=body,
        status="draft",
        provider_name=provider_name,
        model=model,
        prompt_version=PROMPT_VERSIONS["outreach_email"],
        issues=issues,
    )
    db.add(outreach)
    db.commit()
    db.refresh(outreach)
    log_activity(
        db,
        "outreach_draft_created",
        f"Created an outreach draft for {contact.email} about job #{job.id}.",
        meta={"outreach_id": outreach.id, "job_id": job.id, "issues": len(issues)},
    )
    return outreach


def update_draft(db: Session, outreach: Outreach, *, subject: str | None, body: str | None) -> Outreach:
    if outreach.status == "sent":
        raise UnsafeOperation("Sent emails cannot be edited.")
    data = profile_data(get_profile(db))
    if subject is not None:
        outreach.subject = textutils.normalize_ws(subject)[:300]
    if body is not None:
        outreach.body = body[:6000]
    if OPT_OUT not in outreach.body:
        outreach.body = f"{outreach.body}\n\n{OPT_OUT}".strip()
    outreach.issues = unsupported_metrics(f"{outreach.subject}\n{outreach.body}", data)
    outreach.status = "draft"
    outreach.approved_at = None
    db.commit()
    db.refresh(outreach)
    return outreach


def approve_draft(db: Session, outreach: Outreach) -> Outreach:
    if outreach.status == "sent":
        raise UnsafeOperation("This email was already sent.")
    if not outreach.subject.strip() or not outreach.body.strip():
        raise ValidationFailure("The draft needs a subject and body before approval.")
    if outreach.issues:
        raise ValidationFailure(
            "Resolve the flagged issues before approval: " + "; ".join(outreach.issues[:4])
        )
    outreach.status = "approved"
    outreach.approved_at = utcnow()
    db.commit()
    db.refresh(outreach)
    return outreach


def _sent_today(db: Session) -> int:
    today = utcnow().date()
    sent = db.scalars(select(Outreach).where(Outreach.status == "sent")).all()
    return sum(1 for row in sent if row.sent_at and row.sent_at.date() == today)


async def send_draft(db: Session, outreach: Outreach, *, confirm: bool, typed_confirmation: str) -> Outreach:
    if not confirm or typed_confirmation.strip().upper() != "SEND":
        raise UnsafeOperation(
            "Sending requires the confirmation checkbox and typing SEND. Nothing was sent."
        )
    if outreach.status != "approved":
        raise UnsafeOperation("Approve the draft before sending it.")
    settings = sender.get_settings(db)
    if not settings["host"] or not settings["from_email"]:
        raise ValidationFailure("Configure SMTP settings before sending.")
    daily_limit = int(settings.get("daily_limit") or 10)
    if _sent_today(db) >= daily_limit:
        raise UnsafeOperation(
            f"Daily outreach limit ({daily_limit}) reached. Wait until tomorrow or raise the limit."
        )
    duplicate = db.scalar(
        select(Outreach).where(
            Outreach.status == "sent",
            Outreach.contact_email == outreach.contact_email,
            Outreach.job_id == outreach.job_id,
        )
    )
    if duplicate is not None:
        raise UnsafeOperation("An email to this contact about this job was already sent.")
    password = secret_store.get(sender.SMTP_SECRET_REF)
    try:
        message_id = await asyncio.to_thread(
            sender.send_via_smtp,
            settings,
            password,
            to_email=outreach.contact_email,
            subject=outreach.subject,
            body=outreach.body,
        )
    except Exception as exc:  # noqa: BLE001
        outreach.status = "failed"
        outreach.error = f"{type(exc).__name__}: {str(exc)[:300]}"
        db.commit()
        log_activity(
            db,
            "outreach_send_failed",
            f"Outreach send failed for {outreach.contact_email}: {outreach.error}",
            level="error",
            meta={"outreach_id": outreach.id, "job_id": outreach.job_id},
        )
        raise ValidationFailure(f"Email could not be sent: {outreach.error[:200]}") from exc
    outreach.status = "sent"
    outreach.sent_at = utcnow()
    outreach.message_id = message_id
    outreach.error = ""
    db.commit()
    db.refresh(outreach)
    log_activity(
        db,
        "outreach_sent",
        f"Sent outreach to {outreach.contact_email} about job #{outreach.job_id}.",
        meta={"outreach_id": outreach.id, "job_id": outreach.job_id, "contact": outreach.contact_email},
    )
    return outreach


def serialize_outreach(db: Session, outreach: Outreach) -> dict:
    job = db.get(Job, outreach.job_id) if outreach.job_id else None
    return {
        "id": outreach.id,
        "job_id": outreach.job_id,
        "contact_id": outreach.contact_id,
        "company": outreach.company,
        "contact_name": outreach.contact_name,
        "contact_email": outreach.contact_email,
        "subject": outreach.subject,
        "body": outreach.body,
        "status": outreach.status,
        "provider_name": outreach.provider_name,
        "model": outreach.model,
        "prompt_version": outreach.prompt_version,
        "issues": outreach.issues or [],
        "approved_at": iso(outreach.approved_at),
        "sent_at": iso(outreach.sent_at),
        "message_id": outreach.message_id,
        "error": outreach.error,
        "created_at": iso(outreach.created_at),
        "job_title": job.title if job else None,
    }


def list_outreach(db: Session, *, status: str | None = None) -> list[Outreach]:
    query = select(Outreach)
    if status:
        query = query.where(Outreach.status == status)
    return list(db.scalars(query.order_by(Outreach.id.desc())).all())


def get_outreach(db: Session, outreach_id: int) -> Outreach:
    row = db.get(Outreach, outreach_id)
    if row is None:
        raise NotFoundError("Outreach draft not found.")
    return row


def delete_outreach(db: Session, outreach: Outreach) -> None:
    if outreach.status == "sent":
        raise UnsafeOperation("Sent outreach is kept as a record and cannot be deleted.")
    db.delete(outreach)
    db.commit()
