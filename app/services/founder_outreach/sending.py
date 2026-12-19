from __future__ import annotations

import asyncio
import random
import re
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, UnsafeOperation, ValidationFailure
from app.core.logging import get_logger
from app.core.timeutils import iso, utcnow
from app.db.models import (
    EmailSendAttempt,
    EmailSendEvent,
    FounderContact,
    OpportunityMatch,
    OutreachCampaign,
    OutreachEmail,
    Startup,
    StartupResearch,
    SuppressionRecord,
)
from app.services.activity import log_activity
from app.services.founder_outreach.email_providers.base import EmailMessage
from app.services.founder_outreach.email_providers.factory import build_provider
from app.services.founder_outreach.provider_settings import get_settings as get_provider_settings

log = get_logger(__name__)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
RETRYABLE_STATUSES = {"queued", "failed"}
MAX_SEND_ATTEMPTS = 3


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _tz(campaign: OutreachCampaign):
    try:
        return ZoneInfo(campaign.timezone or "Africa/Mbabane")
    except Exception:  # noqa: BLE001
        return timezone.utc


def _local_now(campaign: OutreachCampaign) -> datetime:
    return utcnow().astimezone(_tz(campaign))


def _window_open(campaign: OutreachCampaign, now: datetime | None = None) -> bool:
    local = (now or _local_now(campaign)).astimezone(_tz(campaign))
    today = local.date()
    if campaign.start_date and today < campaign.start_date:
        return False
    if campaign.end_date and today > campaign.end_date:
        return False
    days = campaign.send_days or ["mon", "tue", "wed", "thu", "fri"]
    if local.strftime("%a").lower()[:3] not in {str(day).lower()[:3] for day in days}:
        return False
    start = str(campaign.send_window_start or "09:00")
    end = str(campaign.send_window_end or "17:00")
    try:
        h1, m1 = [int(part) for part in start.split(":", 1)]
        h2, m2 = [int(part) for part in end.split(":", 1)]
    except ValueError:
        return False
    return (h1, m1) <= (local.hour, local.minute) <= (h2, m2)


def _sent_today(db: Session, campaign: OutreachCampaign) -> int:
    local = _local_now(campaign)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    end = start + timedelta(days=1)
    rows = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.campaign_id == campaign.id,
            OutreachEmail.sent_at.is_not(None),
            OutreachEmail.sent_at >= start,
            OutreachEmail.sent_at < end,
        )
    ).all()
    return len(rows)


def _campaign_contact_count(db: Session, campaign: OutreachCampaign) -> int:
    rows = db.scalars(
        select(OutreachEmail.contact_id).where(
            OutreachEmail.campaign_id == campaign.id,
            OutreachEmail.status.notin_(["cancelled", "rejected"]),
        )
    ).all()
    return len(set(rows))


def ensure_unsubscribe_token(db: Session, contact: FounderContact) -> str:
    if contact.unsubscribe_token:
        return contact.unsubscribe_token
    contact.unsubscribe_token = secrets.token_urlsafe(32)
    db.flush()
    return contact.unsubscribe_token


def unsubscribe_url(db: Session, contact: FounderContact) -> str:
    token = ensure_unsubscribe_token(db, contact)
    base = get_provider_settings(db).get("public_base_url") or "http://127.0.0.1:8000"
    return f"{base.rstrip('/')}/api/founder-outreach/unsubscribe/{token}"


def _active_suppression(db: Session, email: str) -> SuppressionRecord | None:
    value = (email or "").lower()
    domain = value.split("@", 1)[1] if "@" in value else ""
    row = db.scalar(
        select(SuppressionRecord).where(
            SuppressionRecord.active.is_(True),
            SuppressionRecord.scope == "email",
            SuppressionRecord.email == value,
        )
    )
    if row:
        return row
    if domain:
        return db.scalar(
            select(SuppressionRecord).where(
                SuppressionRecord.active.is_(True),
                SuppressionRecord.scope == "domain",
                SuppressionRecord.domain == domain,
            )
        )
    return None


def add_suppression(
    db: Session,
    *,
    email: str = "",
    domain: str = "",
    reason: str = "manual",
    source: str = "manual",
    notes: str = "",
) -> SuppressionRecord:
    email = (email or "").strip().lower()
    domain = (domain or "").strip().lower()
    if email and not EMAIL_RE.match(email):
        raise ValidationFailure("Suppression email is invalid.")
    if not email and not domain:
        raise ValidationFailure("Provide an email address or domain to suppress.")
    scope = "domain" if domain else "email"
    stored_email = email or f"*@{domain}"
    existing = db.scalar(select(SuppressionRecord).where(SuppressionRecord.email == stored_email))
    if existing:
        existing.active = True
        existing.reason = reason[:40]
        existing.source = source[:80]
        existing.notes = notes[:3000]
        existing.domain = domain
        existing.scope = scope
        db.commit()
        return existing
    row = SuppressionRecord(
        email=stored_email,
        domain=domain,
        scope=scope,
        reason=reason[:40],
        source=source[:80],
        notes=notes[:3000],
        active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    log_activity(
        db,
        "contact_suppressed",
        f"Suppressed {email or domain} ({reason}).",
        meta={"email": email, "domain": domain, "reason": reason, "scope": scope},
    )
    return row


def remove_suppression(db: Session, suppression_id: int) -> SuppressionRecord:
    row = db.get(SuppressionRecord, suppression_id)
    if row is None:
        raise NotFoundError("Suppression record not found.")
    row.active = False
    db.commit()
    db.refresh(row)
    return row


def suppress_contact(db: Session, contact: FounderContact, reason: str, notes: str = "") -> None:
    add_suppression(
        db,
        email=contact.email,
        reason=reason,
        source="founder_outreach",
        notes=notes,
    )
    contact.status = "suppressed"
    pending = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.contact_id == contact.id,
            OutreachEmail.status.in_(["draft", "needs_review", "approved", "queued", "scheduled", "failed"]),
        )
    ).all()
    for email in pending:
        email.status = "cancelled"
        email.cancelled_at = utcnow()
        email.error = f"Cancelled because contact was suppressed ({reason})."
    db.commit()


def _eligibility(
    db: Session,
    email: OutreachEmail,
    *,
    require_window: bool = True,
    require_active: bool = True,
) -> list[str]:
    errors = []
    campaign = db.get(OutreachCampaign, email.campaign_id)
    contact = db.get(FounderContact, email.contact_id)
    startup = db.get(Startup, email.startup_id)
    research = db.get(StartupResearch, email.research_id) if email.research_id else None
    opportunity = db.get(OpportunityMatch, email.opportunity_id) if email.opportunity_id else None
    if campaign is None:
        errors.append("Campaign not found.")
        return errors
    if not campaign.campaign_approved_at:
        errors.append("Campaign is not approved.")
    if require_active and campaign.status != "active":
        errors.append(f"Campaign is not active (status={campaign.status}).")
    if email.campaign_id != campaign.id:
        errors.append("Email does not belong to the campaign.")
    if contact is None or startup is None:
        errors.append("Contact or startup not found.")
        return errors
    if contact.campaign_id != campaign.id or contact.startup_id != startup.id:
        errors.append("Contact does not belong to this campaign/startup.")
    if not contact.email or not EMAIL_RE.match(contact.email):
        errors.append("Recipient email is invalid.")
    if contact.contact_type == "founder":
        if contact.review_required or not contact.founder_names:
            errors.append("Recipient is not a verified eligible founder contact.")
    elif contact.contact_type == "company_inbox":
        if not campaign.include_company_inboxes:
            errors.append("Company inboxes are disabled for this campaign.")
    elif contact.contact_type == "team_member":
        if not campaign.include_team_members:
            errors.append("Team-member contacts are disabled for this campaign.")
    else:
        errors.append("Recipient contact type is not eligible for outreach.")
    if contact.status in {"unsubscribed", "suppressed", "bounced"}:
        errors.append("Recipient has opted out, bounced, or is suppressed.")
    if research is None or research.review_status != "approved" or research.status not in {"completed", "partial"}:
        errors.append("Research is not approved and complete.")
    if opportunity is None or opportunity.status != "approved" or not opportunity.is_primary:
        errors.append("The approved primary opportunity is missing.")
    if not email.quality.get("approval_allowed"):
        errors.append("Email quality gates are not satisfied.")
    if email.delivery_uncertain:
        errors.append("Previous delivery is uncertain; reconcile manually before retrying.")
    if _active_suppression(db, contact.email):
        errors.append("Recipient is suppressed.")
    duplicate = db.scalar(
        select(OutreachEmail).where(
            OutreachEmail.campaign_id == campaign.id,
            OutreachEmail.contact_id == contact.id,
            OutreachEmail.status == "sent",
            OutreachEmail.id != email.id,
            OutreachEmail.followup_index == email.followup_index,
        )
    )
    if duplicate is not None:
        errors.append("An email for this contact/campaign already sent.")
    if email.attempt_count >= MAX_SEND_ATTEMPTS and email.status != "approved":
        errors.append("Maximum send attempts reached.")
    if _campaign_contact_count(db, campaign) > int(campaign.max_contacts or 100):
        errors.append("Campaign maximum contacts reached.")
    if _sent_today(db, campaign) >= int(campaign.daily_limit or 10):
        errors.append("Daily sending limit reached.")
    if require_window and not _window_open(campaign):
        errors.append("Sending window is closed.")
    try:
        build_provider(db)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Email provider is not configured or healthy: {str(exc)[:200]}")
    return errors


def queue_email(db: Session, email: OutreachEmail) -> OutreachEmail:
    campaign = db.get(OutreachCampaign, email.campaign_id)
    if campaign is None or not campaign.campaign_approved_at:
        raise ValidationFailure("Campaign must be approved before queueing.")
    if email.status not in {"approved", "queued", "scheduled"}:
        raise ValidationFailure("Only approved emails can be queued.")
    if email.status == "approved":
        errors = _eligibility(db, email, require_window=False, require_active=False)
        if errors:
            raise ValidationFailure("; ".join(errors))
        email.status = "queued"
        email.queued_at = utcnow()
        email.scheduled_at = email.scheduled_at or utcnow()
        ensure_unsubscribe_token(db, db.get(FounderContact, email.contact_id))
        db.commit()
        db.refresh(email)
        _event(db, email, "email_queued", "Email queued for sending.")
    return email


def queue_campaign(db: Session, campaign_id: int) -> dict:
    campaign = db.get(OutreachCampaign, campaign_id)
    if campaign is None:
        raise NotFoundError("Campaign not found.")
    if not campaign.campaign_approved_at:
        raise ValidationFailure("Approve the campaign before queueing emails.")
    emails = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.campaign_id == campaign.id,
            OutreachEmail.status == "approved",
        )
    ).all()
    queued = 0
    errors = []
    for email in emails:
        try:
            queue_email(db, email)
            queued += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"email {email.id}: {str(exc)[:180]}")
    return {"approved": len(emails), "queued": queued, "errors": errors[:20]}


def _event(db: Session, email: OutreachEmail, event_type: str, detail: str, *, meta=None, provider_message_id=""):
    event = EmailSendEvent(
        email_id=email.id,
        event_type=event_type,
        detail=detail[:2000],
        provider_message_id=(provider_message_id or "")[:500],
        meta=meta or {},
        occurred_at=utcnow(),
    )
    db.add(event)
    db.flush()
    log_activity(
        db,
        event_type,
        detail[:500],
        meta={
            "campaign_id": email.campaign_id,
            "startup_id": email.startup_id,
            "contact_id": email.contact_id,
            "email_id": email.id,
            "provider_message_id": provider_message_id,
            **(meta or {}),
        },
    )


def _claim(db: Session, email: OutreachEmail) -> EmailSendAttempt:
    attempt_no = (email.attempt_count or 0) + 1
    key = f"founder-email:{email.id}:followup:{email.followup_index}:attempt:{attempt_no}"
    result = db.execute(
        update(OutreachEmail)
        .where(
            OutreachEmail.id == email.id,
            OutreachEmail.status.in_(["approved", "queued", "failed"]),
            OutreachEmail.sent_at.is_(None),
        )
        .values(
            status="sending",
            sending_started_at=utcnow(),
            last_attempt_at=utcnow(),
            attempt_count=attempt_no,
            error="",
        )
    )
    if result.rowcount != 1:
        db.rollback()
        raise UnsafeOperation("Email was already claimed or is no longer sendable.")
    attempt = EmailSendAttempt(
        email_id=email.id,
        campaign_id=email.campaign_id,
        contact_id=email.contact_id,
        attempt_no=attempt_no,
        idempotency_key=key,
        status="claimed",
        provider="",
        request_started_at=utcnow(),
    )
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise UnsafeOperation("This send attempt was already claimed.") from exc
    db.refresh(email)
    db.refresh(attempt)
    _event(db, email, "email_claimed", "Email claimed for sending.", meta={"attempt": attempt_no})
    db.commit()
    return attempt


def _provider_message(email: OutreachEmail, contact: FounderContact, db: Session, settings: dict) -> EmailMessage:
    token_url = unsubscribe_url(db, contact)
    body = email.body.strip()
    footer_parts = [
        "",
        "--",
        f"You are receiving this email because {settings.get('sender_name') or settings.get('from_email') or 'the sender'} contacted you about {email.recipient_email and 'your company'}.",
        f"Unsubscribe: {token_url}",
    ]
    if settings.get("compliance_text"):
        footer_parts.insert(3, settings["compliance_text"].strip())
    if "unsubscribe" not in body.lower():
        body = body + "\n".join(footer_parts)
    clean = lambda value: re.sub(r"[\r\n]+", " ", str(value or "")).strip()
    return EmailMessage(
        to_email=clean(email.recipient_email),
        subject=clean(email.subject)[:300],
        body=body,
        from_email=clean(settings.get("from_email", "")),
        from_name=clean(settings.get("sender_name", ""))[:200],
        reply_to=clean(settings.get("reply_to", "")),
        message_id=email.message_id or "",
        headers={
            "List-Unsubscribe": f"<{token_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
        in_reply_to=email.reply_message_id or "",
        references=[email.reply_message_id] if email.reply_message_id else [],
    )


async def send_email(
    db: Session,
    email: OutreachEmail,
    *,
    provider=None,
    require_window: bool = True,
) -> EmailSendAttempt:
    campaign = db.get(OutreachCampaign, email.campaign_id)
    if campaign is None:
        raise NotFoundError("Campaign not found.")
    if email.status not in {"approved", "queued", "failed"}:
        raise ValidationFailure("Only approved or queued emails can be sent.")
    if email.sent_at is not None:
        raise UnsafeOperation("This email has already been sent.")
    if email.delivery_uncertain:
        raise UnsafeOperation("Delivery is uncertain; reconcile before sending.")
    errors = _eligibility(db, email, require_window=require_window)
    if errors:
        raise ValidationFailure("; ".join(errors))
    attempt = _claim(db, email)
    email = db.get(OutreachEmail, email.id)
    contact = db.get(FounderContact, email.contact_id)
    settings = get_provider_settings(db)
    chosen = provider or build_provider(db)
    message = _provider_message(email, contact, db, settings)
    attempt.provider = chosen.name
    attempt.request_started_at = utcnow()
    db.commit()
    _event(db, email, "email_send_attempted", f"Sending via {chosen.name}.", meta={"attempt": attempt.attempt_no})

    result = await asyncio.to_thread(chosen.send, message)
    attempt.completed_at = utcnow()
    attempt.provider_message_id = result.provider_message_id or None
    email.last_attempt_at = utcnow()
    email.message_id = result.provider_message_id or email.message_id
    if result.ok:
        attempt.status = "sent"
        email.status = "sent"
        email.delivery_status = "provider_accepted"
        email.sent_at = utcnow()
        email.next_attempt_at = None
        email.error = ""
        campaign.last_sent_at = email.sent_at
        if campaign.followups_enabled and email.followup_index < int(campaign.max_followups or 2):
            delays = campaign.followup_delays or [4, 7]
            index = min(email.followup_index, len(delays) - 1)
            days = int(delays[index]) if delays else 4
            email.next_followup_at = email.sent_at + timedelta(days=max(1, days))
        campaign.next_send_at = email.sent_at + timedelta(
            seconds=random.randint(
                max(60, int(campaign.min_interval_seconds or 180)),
                max(int(campaign.min_interval_seconds or 180), int(campaign.max_interval_seconds or 300)),
            )
        )
        db.commit()
        _event(
            db,
            email,
            "email_sent",
            "Provider accepted the email.",
            meta={"attempt": attempt.attempt_no, "delivery_status": "provider_accepted"},
            provider_message_id=result.provider_message_id,
        )
        db.commit()
        return attempt
    if result.uncertain:
        attempt.status = "uncertain"
        email.status = "failed"
        email.delivery_status = "uncertain"
        email.delivery_uncertain = True
        email.error = result.error[:3000]
        db.commit()
        _event(
            db,
            email,
            "email_delivery_uncertain",
            f"Delivery uncertain: {result.error[:500]}",
            meta={"attempt": attempt.attempt_no},
            provider_message_id=result.provider_message_id,
        )
        db.commit()
        return attempt
    attempt.status = "failed"
    attempt.error = result.error[:3000]
    email.error = result.error[:3000]
    email.delivery_status = "failed"
    if result.retryable and email.attempt_count < MAX_SEND_ATTEMPTS:
        email.status = "queued"
        email.next_attempt_at = utcnow() + timedelta(minutes=15 * (2 ** (email.attempt_count - 1)))
    else:
        email.status = "failed"
        email.next_attempt_at = None
    db.commit()
    _event(
        db,
        email,
        "email_failed",
        f"Send failed: {result.error[:500]}",
        meta={"attempt": attempt.attempt_no, "retryable": result.retryable},
        provider_message_id=result.provider_message_id,
    )
    db.commit()
    return attempt


def cancel_email(db: Session, email: OutreachEmail, reason: str = "") -> OutreachEmail:
    if email.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be cancelled.")
    email.status = "cancelled"
    email.cancelled_at = utcnow()
    email.error = (reason or "Cancelled by user.")[:3000]
    db.commit()
    db.refresh(email)
    _event(db, email, "email_cancelled", email.error)
    db.commit()
    return email


def approve_campaign(db: Session, campaign: OutreachCampaign) -> OutreachCampaign:
    campaign.campaign_approved_at = utcnow()
    campaign.status = "approved"
    db.commit()
    db.refresh(campaign)
    log_activity(db, "campaign_approved", f"Approved campaign '{campaign.name}'.", meta={"campaign_id": campaign.id})
    return campaign


def start_campaign(db: Session, campaign: OutreachCampaign) -> OutreachCampaign:
    if not campaign.campaign_approved_at:
        raise ValidationFailure("Approve the campaign before starting it.")
    if campaign.status == "stopped":
        raise UnsafeOperation("A stopped campaign cannot be restarted; create a new campaign.")
    build_provider(db)
    campaign.status = "active"
    campaign.started_at = campaign.started_at or utcnow()
    campaign.paused_at = None
    campaign.next_send_at = campaign.next_send_at or utcnow()
    db.commit()
    queue_campaign(db, campaign.id)
    log_activity(db, "campaign_started", f"Started campaign '{campaign.name}'.", meta={"campaign_id": campaign.id})
    return campaign


def pause_campaign(db: Session, campaign: OutreachCampaign) -> OutreachCampaign:
    if campaign.status != "active":
        raise ValidationFailure("Only an active campaign can be paused.")
    campaign.status = "paused"
    campaign.paused_at = utcnow()
    db.commit()
    db.refresh(campaign)
    log_activity(db, "campaign_paused", f"Paused campaign '{campaign.name}'.", meta={"campaign_id": campaign.id})
    return campaign


def resume_campaign(db: Session, campaign: OutreachCampaign) -> OutreachCampaign:
    if campaign.status != "paused":
        raise ValidationFailure("Only a paused campaign can be resumed.")
    build_provider(db)
    campaign.status = "active"
    campaign.paused_at = None
    campaign.next_send_at = utcnow()
    db.commit()
    db.refresh(campaign)
    log_activity(db, "campaign_resumed", f"Resumed campaign '{campaign.name}'.", meta={"campaign_id": campaign.id})
    return campaign


def stop_campaign(db: Session, campaign: OutreachCampaign) -> OutreachCampaign:
    campaign.status = "stopped"
    campaign.stopped_at = utcnow()
    pending = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.campaign_id == campaign.id,
            OutreachEmail.status.in_(["draft", "needs_review", "approved", "queued", "scheduled", "failed"]),
        )
    ).all()
    for email in pending:
        email.status = "cancelled"
        email.cancelled_at = utcnow()
        email.error = "Campaign stopped; unsent email cancelled."
    for contact_id in {email.contact_id for email in pending}:
        cancel_followups(db, contact_id, "campaign stopped")
    db.commit()
    db.refresh(campaign)
    log_activity(db, "campaign_stopped", f"Stopped campaign '{campaign.name}'.", meta={"campaign_id": campaign.id})
    return campaign


async def execute_campaign_tick(db: Session) -> dict:
    now = utcnow()
    campaigns = db.scalars(
        select(OutreachCampaign).where(
            OutreachCampaign.status == "active",
            OutreachCampaign.auto_send.is_(True),
            OutreachCampaign.campaign_approved_at.is_not(None),
        )
    ).all()
    sent = 0
    skipped = []
    for campaign in campaigns:
        if campaign.next_send_at and _aware(campaign.next_send_at) > now:
            continue
        if not _window_open(campaign):
            skipped.append({"campaign_id": campaign.id, "reason": "window_closed"})
            continue
        if _sent_today(db, campaign) >= int(campaign.daily_limit or 10):
            skipped.append({"campaign_id": campaign.id, "reason": "daily_limit"})
            continue
        email = db.scalar(
            select(OutreachEmail)
            .where(
                OutreachEmail.campaign_id == campaign.id,
                OutreachEmail.status.in_(["queued", "approved"]),
                OutreachEmail.sent_at.is_(None),
                OutreachEmail.delivery_uncertain.is_(False),
                (OutreachEmail.next_attempt_at.is_(None) | (OutreachEmail.next_attempt_at <= now)),
            )
            .order_by(OutreachEmail.scheduled_at.nullslast(), OutreachEmail.id)
        )
        if email is None:
            continue
        try:
            await send_email(db, email, require_window=True)
            sent += 1
        except Exception as exc:  # noqa: BLE001
            skipped.append({"campaign_id": campaign.id, "email_id": email.id, "reason": str(exc)[:180]})
    return {"sent": sent, "skipped": skipped}




def cancel_followups(db: Session, contact_id: int, reason: str) -> int:
    emails = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.contact_id == contact_id,
            OutreachEmail.followup_index > 0,
            OutreachEmail.status.in_(["draft", "needs_review", "approved", "queued", "scheduled", "failed"]),
        )
    ).all()
    for email in emails:
        email.status = "cancelled"
        email.cancelled_at = utcnow()
        email.error = f"Follow-up cancelled: {reason}"[:3000]
    for email in db.scalars(
        select(OutreachEmail).where(OutreachEmail.contact_id == contact_id)
    ).all():
        if email.next_followup_at is not None:
            email.next_followup_at = None
    db.flush()
    return len(emails)


def mark_replied(db: Session, contact: FounderContact, *, message_id: str = "", summary: str = "") -> FounderContact:
    contact.replied_at = utcnow()
    campaigns = db.scalars(
        select(OutreachEmail).where(OutreachEmail.contact_id == contact.id)
    ).all()
    cancel_followups(db, contact.id, "recipient replied")
    for email in campaigns:
        if email.sent_at is not None:
            email.reply_detected_at = contact.replied_at
            email.reply_message_id = (message_id or email.reply_message_id or "")[:500]
            email.reply_summary = (summary or email.reply_summary or "")[:2000]
            email.status = "replied"
        elif email.status in {"draft", "needs_review", "approved", "queued", "scheduled"}:
            email.status = "cancelled"
            email.cancelled_at = utcnow()
            email.error = "Cancelled after recipient reply."
    db.commit()
    db.refresh(contact)
    log_activity(db, "reply_manually_recorded", f"Recorded reply from {contact.email}.", meta={"contact_id": contact.id})
    return contact


def mark_bounced(
    db: Session,
    email: OutreachEmail,
    *,
    bounce_type: str = "hard",
    reason: str = "",
    message_id: str = "",
) -> OutreachEmail:
    email.bounce_type = "soft" if bounce_type == "soft" else "hard"
    email.bounce_reason = (reason or "")[:3000]
    email.bounced_at = utcnow()
    email.status = "bounced"
    email.delivery_status = "bounced"
    email.message_id = message_id or email.message_id
    contact = db.get(FounderContact, email.contact_id)
    if contact is not None:
        contact.bounced_at = email.bounced_at
        if email.bounce_type == "hard":
            suppress_contact(db, contact, "hard_bounce", reason)
    pending = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.contact_id == email.contact_id,
            OutreachEmail.status.in_(["draft", "needs_review", "approved", "queued", "scheduled"]),
        )
    ).all()
    for item in pending:
        item.status = "cancelled"
        item.cancelled_at = utcnow()
        item.error = "Cancelled after bounce."
    cancel_followups(db, email.contact_id, "recipient bounced")
    db.commit()
    db.refresh(email)
    _event(db, email, "bounce_detected", f"{email.bounce_type} bounce: {reason[:500]}", meta={"bounce_type": email.bounce_type}, provider_message_id=message_id)
    db.commit()
    return email


def reconcile_uncertain(db: Session, email: OutreachEmail, *, delivered: bool, notes: str = "") -> OutreachEmail:
    if not email.delivery_uncertain:
        raise ValidationFailure("Email delivery is not marked uncertain.")
    email.delivery_uncertain = False
    if delivered:
        email.status = "sent"
        email.delivery_status = "provider_accepted_reconciled"
        email.sent_at = email.sent_at or utcnow()
    else:
        email.status = "failed"
        email.delivery_status = "failed_reconciled"
        email.error = notes[:3000]
    db.commit()
    db.refresh(email)
    _event(db, email, "email_reconciled", notes or ("Marked delivered." if delivered else "Marked failed."))
    db.commit()
    return email

def unsubscribe_by_token(db: Session, token: str) -> FounderContact:
    token = (token or "").strip()
    if not token:
        raise NotFoundError("Unsubscribe link is invalid.")
    contact = db.scalar(
        select(FounderContact).where(FounderContact.unsubscribe_token == token)
    )
    if contact is None:
        raise NotFoundError("Unsubscribe link is invalid or expired.")
    contact.status = "unsubscribed"
    add_suppression(
        db,
        email=contact.email,
        reason="unsubscribe",
        source="public_unsubscribe",
        notes="One-click unsubscribe",
    )
    cancel_followups(db, contact.id, "recipient unsubscribed")
    pending = db.scalars(
        select(OutreachEmail).where(
            OutreachEmail.contact_id == contact.id,
            OutreachEmail.status.in_(["draft", "needs_review", "approved", "queued", "scheduled", "failed"]),
        )
    ).all()
    for email in pending:
        email.status = "cancelled"
        email.cancelled_at = utcnow()
        email.error = "Cancelled after unsubscribe."
    db.commit()
    db.refresh(contact)
    log_activity(
        db,
        "unsubscribe_received",
        "Recipient unsubscribed via public link.",
        meta={"contact_id": contact.id, "campaign_id": contact.campaign_id},
    )
    return contact

def mark_sent_manual(db: Session, email: OutreachEmail, notes: str = "") -> OutreachEmail:
    if email.sent_at is not None:
        raise UnsafeOperation("This email is already marked as sent.")
    if email.status in {"rejected", "cancelled"}:
        raise UnsafeOperation("Rejected or cancelled emails cannot be marked as sent.")
    if email.delivery_uncertain:
        raise UnsafeOperation("Delivery is uncertain; reconcile it before manual marking.")
    email.status = "sent"
    email.delivery_status = "manual_gmail_web"
    email.sent_at = utcnow()
    email.reviewed_at = utcnow()
    email.approved_at = email.approved_at or utcnow()
    email.error = ""
    email.review_notes = (
        "Sent manually through Gmail web. Provider acceptance is not confirmed by AutoApply."
        + (f" {notes}" if notes else "")
    )[:3000]
    db.commit()
    db.refresh(email)
    _event(
        db,
        email,
        "email_manually_marked_sent",
        "User recorded the email as sent manually through Gmail web.",
        meta={"delivery_status": "manual_gmail_web"},
    )
    db.commit()
    log_activity(
        db,
        "email_manually_marked_sent",
        f"Recorded manual Gmail send for {email.recipient_email}.",
        meta={"campaign_id": email.campaign_id, "email_id": email.id},
    )
    return email
