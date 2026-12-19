from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timeutils import iso
from app.db.models import (
    ActivityLog,
    EmailSendEvent,
    FounderContact,
    OutreachCampaign,
    OutreachEmail,
    SuppressionRecord,
)


def campaign_analytics(db: Session, campaign_id: int) -> dict:
    campaign = db.get(OutreachCampaign, campaign_id)
    if campaign is None:
        from app.core.errors import NotFoundError

        raise NotFoundError("Campaign not found.")
    emails = list(
        db.scalars(select(OutreachEmail).where(OutreachEmail.campaign_id == campaign_id)).all()
    )
    contacts = list(
        db.scalars(select(FounderContact).where(FounderContact.campaign_id == campaign_id)).all()
    )
    suppressed = [
        row
        for row in db.scalars(
            select(SuppressionRecord).where(SuppressionRecord.active.is_(True))
        ).all()
        if any(row.email == contact.email.lower() or (row.domain and contact.email.lower().endswith("@" + row.domain)) for contact in contacts)
    ]
    counts = {
        "startups": len({email.startup_id for email in emails}),
        "contacts": len(contacts),
        "eligible_contacts": sum(1 for contact in contacts if contact.auto_send_eligible and not contact.review_required),
        "excluded_contacts": sum(1 for contact in contacts if not contact.auto_send_eligible or contact.review_required),
        "drafts": sum(1 for email in emails if email.status in {"draft", "needs_review"}),
        "approved": sum(1 for email in emails if email.status == "approved"),
        "queued": sum(1 for email in emails if email.status == "queued"),
        "scheduled": sum(1 for email in emails if email.status == "scheduled"),
        "sending": sum(1 for email in emails if email.status == "sending"),
        "sent": sum(1 for email in emails if email.sent_at is not None),
        "provider_accepted": sum(1 for email in emails if email.delivery_status in {"provider_accepted", "provider_accepted_reconciled"}),
        "failed": sum(1 for email in emails if email.status == "failed"),
        "hard_bounces": sum(1 for email in emails if email.bounce_type == "hard"),
        "soft_bounces": sum(1 for email in emails if email.bounce_type == "soft"),
        "replies": sum(1 for email in emails if email.reply_detected_at is not None),
        "unsubscribes": sum(1 for row in suppressed if row.reason == "unsubscribe"),
        "suppressed": len(suppressed),
        "followups_scheduled": sum(1 for email in emails if email.followup_index > 0 and email.status in {"draft", "needs_review", "approved", "queued", "scheduled"}),
        "followups_sent": sum(1 for email in emails if email.followup_index > 0 and email.sent_at is not None),
        "followups_cancelled": sum(1 for email in emails if email.followup_index > 0 and email.status == "cancelled"),
        "delivery_uncertain": sum(1 for email in emails if email.delivery_uncertain),
    }
    sent = counts["sent"]
    replies = counts["replies"]
    bounces = counts["hard_bounces"] + counts["soft_bounces"]
    unsubscribes = counts["unsubscribes"]
    rates = {
        "reply_rate": round(replies / sent * 100, 1) if sent else 0,
        "bounce_rate": round(bounces / sent * 100, 1) if sent else 0,
        "failure_rate": round(counts["failed"] / len(emails) * 100, 1) if emails else 0,
        "unsubscribe_rate": round(unsubscribes / sent * 100, 1) if sent else 0,
    }
    return {
        "campaign_id": campaign.id,
        "campaign_name": campaign.name,
        "status": campaign.status,
        "auto_send": campaign.auto_send,
        "approved_at": iso(campaign.campaign_approved_at),
        "counts": counts,
        "rates": rates,
        "daily_limit": campaign.daily_limit,
        "sent_today": counts["sent"],
        "next_send_at": iso(campaign.next_send_at),
        "delivery_note": "Sent counts mean provider acceptance, not guaranteed inbox delivery.",
    }


def campaign_activity(db: Session, campaign_id: int, limit: int = 100) -> list[dict]:
    rows = db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc()).limit(limit * 4)).all()
    values = []
    for row in rows:
        meta = row.meta or {}
        if meta.get("campaign_id") != campaign_id:
            continue
        values.append(
            {
                "id": row.id,
                "event": row.event,
                "message": row.message,
                "level": row.level,
                "meta": meta,
                "created_at": iso(row.created_at),
            }
        )
        if len(values) >= limit:
            break
    return values


def contact_timeline(db: Session, contact_id: int) -> dict:
    contact = db.get(FounderContact, contact_id)
    if contact is None:
        from app.core.errors import NotFoundError

        raise NotFoundError("Contact not found.")
    emails = db.scalars(
        select(OutreachEmail).where(OutreachEmail.contact_id == contact_id).order_by(OutreachEmail.id)
    ).all()
    events = []
    if emails:
        events = db.scalars(
            select(EmailSendEvent)
            .where(EmailSendEvent.email_id.in_([email.id for email in emails]))
            .order_by(EmailSendEvent.occurred_at, EmailSendEvent.id)
        ).all()
    return {
        "contact_id": contact.id,
        "startup_id": contact.startup_id,
        "email": contact.email,
        "contact_type": contact.contact_type,
        "status": contact.status,
        "unsubscribe_token_issued": bool(contact.unsubscribe_token),
        "emails": [
            {
                "id": email.id,
                "subject": email.subject,
                "status": email.status,
                "followup_index": email.followup_index,
                "sent_at": iso(email.sent_at),
                "reply_detected_at": iso(email.reply_detected_at),
                "bounced_at": iso(email.bounced_at),
                "bounce_type": email.bounce_type,
                "error": email.error,
            }
            for email in emails
        ],
        "events": [
            {
                "event": event.event_type,
                "detail": event.detail,
                "occurred_at": iso(event.occurred_at),
                "provider_message_id": event.provider_message_id,
            }
            for event in events
        ],
    }
