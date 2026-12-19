from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import (
    FOUNDER_FOLLOWUP_SYSTEM,
    FOUNDER_FOLLOWUP_USER,
    PROMPT_VERSIONS,
)
from app.ai.router import AIRouter
from app.core.errors import ProviderError, ValidationFailure
from app.core.security import wrap_untrusted
from app.core.timeutils import iso, utcnow
from app.db.models import FounderContact, OutreachCampaign, OutreachEmail
from app.services import textutils
from app.services.activity import log_activity
from app.services.founder_outreach import email_generation as email_service
from app.services.founder_outreach.email_quality import word_count
from app.services.founder_outreach.schemas import FounderEmailDraft


def _messages(context: dict, parent: OutreachEmail) -> list[dict]:
    opportunity = context["opportunity"]
    evidence = [
        {
            "id": item.get("id"),
            "url": item.get("url"),
            "page_title": item.get("page_title"),
            "quote": item.get("quote"),
        }
        for item in (opportunity.evidence or [])
    ]
    return [
        {"role": "system", "content": FOUNDER_FOLLOWUP_SYSTEM},
        {
            "role": "user",
            "content": FOUNDER_FOLLOWUP_USER.format(
                profile=json.dumps(context["sender"], ensure_ascii=False),
                contact_names=", ".join(context["contact"].founder_names or [context["contact"].name]),
                company=context["startup"].name,
                original_subject=parent.subject,
                original_body=parent.body,
                opportunity=wrap_untrusted(
                    "approved_opportunity",
                    json.dumps(
                        {
                            "title": opportunity.title,
                            "observed_context": opportunity.business_problem,
                            "proposed_contribution": opportunity.proposed_contribution,
                            "expected_outcome": opportunity.expected_outcome,
                        },
                        ensure_ascii=False,
                    ),
                    max_chars=9000,
                ),
                evidence=wrap_untrusted(
                    "opportunity_evidence",
                    json.dumps(evidence, ensure_ascii=False),
                    max_chars=12000,
                ),
            ),
        },
    ]


async def generate_followup(
    db: Session,
    parent_email_id: int,
    *,
    force: bool = False,
) -> dict:
    parent = db.get(OutreachEmail, parent_email_id)
    if parent is None:
        raise ValidationFailure("Original email not found.")
    campaign = db.get(OutreachCampaign, parent.campaign_id)
    if campaign is None:
        raise ValidationFailure("Campaign not found.")
    if not campaign.followups_enabled:
        raise ValidationFailure("Follow-ups are disabled for this campaign.")
    if parent.sent_at is None:
        raise ValidationFailure("Follow-up requires a provider-accepted original email.")
    if parent.delivery_uncertain:
        raise ValidationFailure("Cannot follow up while original delivery is uncertain.")
    contact = db.get(FounderContact, parent.contact_id)
    if contact is None or contact.replied_at or contact.bounced_at:
        raise ValidationFailure("Follow-ups are blocked after a reply or bounce.")
    if parent.followup_index >= int(campaign.max_followups or 2):
        raise ValidationFailure("Maximum follow-up count reached.")
    existing = db.scalar(
        select(OutreachEmail).where(
            OutreachEmail.parent_email_id == parent.id,
            OutreachEmail.followup_index == parent.followup_index + 1,
        )
    )
    if existing is not None and not force:
        raise ValidationFailure("A follow-up draft already exists for this email.")
    if existing is not None and existing.sent_at is not None:
        raise ValidationFailure("A follow-up for this email has already been sent.")
    context = email_service._context(db, contact.id)
    router = AIRouter(db)
    if not router.available("founder_followup"):
        raise ProviderError("No AI provider is configured for follow-ups.")
    try:
        draft, provider = await router.generate_structured(
            "founder_followup",
            _messages(context, parent),
            FounderEmailDraft,
            temperature=0.4,
        )
    except ProviderError:
        raise
    draft.subject = textutils.normalize_ws(draft.subject)[:300]
    draft.body = (draft.body or "").strip()[:8000]
    allowed_ids = {item.get("id") for item in (context["opportunity"].evidence or [])}
    draft.evidence_ids = [value for value in draft.evidence_ids if value in allowed_ids]
    if not draft.subject or not draft.body:
        raise ValidationFailure("AI returned an empty follow-up draft.")
    quality = await email_service._assess(
        db,
        draft=draft,
        context=context,
        threshold=int(campaign.min_personalization_score or 80),
        exclude_email_id=existing.id if existing else None,
    )
    status = "draft" if quality.get("approval_allowed") else "needs_review"
    history = [
        {
            "attempt": 1,
            "status": "followup_draft",
            "subject": draft.subject,
            "body": draft.body,
            "word_count": word_count(draft.body),
            "quality": quality,
            "at": iso(utcnow()),
            "provider": provider.name,
            "model": provider.model,
        }
    ]
    values = email_service._email_values(
        context=context,
        draft=draft,
        quality=quality,
        attempts=1,
        history=history,
        status=status,
        provider_name=provider.name,
        model=provider.model,
        error="" if status == "draft" else "; ".join(quality.get("issues", [])[:5]),
    )
    values["parent_email_id"] = parent.id
    values["followup_index"] = parent.followup_index + 1
    values["reply_message_id"] = parent.message_id or parent.reply_message_id
    if existing is None:
        email = OutreachEmail(**values)
        db.add(email)
    else:
        email = existing
        for key, value in values.items():
            setattr(email, key, value)
    parent.next_followup_at = None
    db.commit()
    db.refresh(email)
    log_activity(
        db,
        "followup_scheduled",
        f"Generated follow-up {email.followup_index} for {contact.email}.",
        meta={
            "campaign_id": campaign.id,
            "contact_id": contact.id,
            "email_id": email.id,
            "parent_email_id": parent.id,
            "status": email.status,
        },
    )
    return {"status": email.status, "email": email}


async def process_due_followups(db: Session, limit: int = 10) -> dict:
    now = utcnow()
    parents = db.scalars(
        select(OutreachEmail)
        .where(
            OutreachEmail.sent_at.is_not(None),
            OutreachEmail.delivery_uncertain.is_(False),
            OutreachEmail.next_followup_at.is_not(None),
            OutreachEmail.next_followup_at <= now,
            OutreachEmail.followup_index >= 0,
        )
        .order_by(OutreachEmail.next_followup_at)
        .limit(limit)
    ).all()
    created = 0
    errors = []
    for parent in parents:
        campaign = db.get(OutreachCampaign, parent.campaign_id)
        contact = db.get(FounderContact, parent.contact_id)
        if campaign is None or not campaign.followups_enabled:
            parent.next_followup_at = None
            db.commit()
            continue
        if contact is None or contact.replied_at or contact.bounced_at:
            parent.next_followup_at = None
            db.commit()
            continue
        try:
            await generate_followup(db, parent.id)
            created += 1
        except Exception as exc:  # noqa: BLE001
            errors.append({"email_id": parent.id, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
            db.commit()
    return {"created": created, "errors": errors}
