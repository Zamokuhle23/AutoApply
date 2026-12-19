from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.errors import UnsafeOperation, ValidationFailure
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
from app.services.founder_outreach import sending
from app.services.founder_outreach.email_providers.base import SendResult
from app.services.founder_outreach.provider_settings import public_settings


def setup(db, *, approved=True, active=True, quality=True, company_inbox=False):
    campaign = OutreachCampaign(
        name=f"Sending campaign {uuid.uuid4().hex}",
        status="active" if active else "draft",
        campaign_approved_at=None,
        auto_send=False,
        daily_limit=10,
        min_interval_seconds=180,
        max_interval_seconds=300,
        send_window_start="00:00",
        send_window_end="23:59",
        timezone="UTC",
        send_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        max_contacts=100,
        followups_enabled=False,
    )
    if approved:
        from app.core.timeutils import utcnow

        campaign.campaign_approved_at = utcnow()
    db.add(campaign)
    db.flush()
    startup = Startup(
        campaign_id=campaign.id,
        name="Send Co",
        normalized_name="send co",
        website="https://send.example/",
        normalized_domain="send.example",
        dedupe_key=f"send:{campaign.id}",
    )
    db.add(startup)
    db.flush()
    research = StartupResearch(
        startup_id=startup.id,
        status="completed",
        review_status="approved" if approved else "draft",
        page_count=1,
        source_urls=["https://send.example/"],
        evidence=[
            {
                "id": "E1",
                "url": "https://send.example/",
                "page_title": "Send Co",
                "quote": "Send Co builds workflow software for operations teams.",
                "confidence": 0.9,
            }
        ],
        findings={"description": "Workflow software for operations teams."},
        description="Workflow software for operations teams.",
        products=["workflow software"],
        industry="SaaS",
    )
    db.add(research)
    db.flush()
    opportunity = OpportunityMatch(
        startup_id=startup.id,
        research_id=research.id,
        title="Workflow evaluation service",
        business_area="Operations",
        business_problem="Operations teams use the workflow product.",
        proposed_contribution="Build an evaluation service for workflow quality.",
        expected_outcome="Better reliability.",
        why_skills_relevant="Python and evaluation.",
        relevant_skills=["Python", "evaluation"],
        evidence=research.evidence,
        overall_score=85,
        is_primary=True,
        status="approved" if approved else "draft",
    )
    db.add(opportunity)
    db.flush()
    contact = FounderContact(
        campaign_id=campaign.id,
        startup_id=startup.id,
        name="Sam Founder",
        founder_names=["Sam Founder"],
        email="sam@send.example",
        contact_type="company_inbox" if company_inbox else "founder",
        role="company_inbox" if company_inbox else "founder",
        status="needs_review" if company_inbox else "eligible",
        review_required=company_inbox,
        auto_send_eligible=not company_inbox,
    )
    db.add(contact)
    db.flush()
    email = OutreachEmail(
        campaign_id=campaign.id,
        startup_id=startup.id,
        contact_id=contact.id,
        research_id=research.id,
        opportunity_id=opportunity.id,
        recipient_name="Sam Founder",
        recipient_email=contact.email,
        subject="A workflow reliability idea",
        body=(
            "Hi Sam,\n\nI looked at Send Co's workflow software for operations teams and "
            "thought an evaluation service around workflow quality could be useful. I build "
            "Python and AI evaluation systems and would be glad to compare notes.\n\n"
            "Would a short conversation be worthwhile?\n\nBest,\nAda"
        ),
        word_count=65,
        status="approved" if approved else "draft",
        quality={"approval_allowed": bool(quality)},
        quality_scores={},
        evidence=research.evidence,
        personalization_score=85,
        delivery_uncertain=False,
    )
    db.add(email)
    db.commit()
    db.refresh(email)
    db.refresh(campaign)
    db.refresh(contact)
    return campaign, startup, research, opportunity, contact, email


class FakeProvider:
    name = "fake"
    result = SendResult(True, "accepted", provider_message_id="provider-1")

    def validate(self):
        return None

    def test_connection(self):
        return True, "ok"

    def send(self, message):
        return FakeProvider.result


def install_provider(monkeypatch):
    monkeypatch.setattr(sending, "build_provider", lambda db: FakeProvider())
    FakeProvider.result = SendResult(True, "accepted", provider_message_id="provider-1")


def test_successful_send_is_provider_confirmed_and_idempotent(db, monkeypatch):
    campaign, startup, research, opportunity, contact, email = setup(db)
    install_provider(monkeypatch)
    attempt = asyncio.run(sending.send_email(db, email))
    assert attempt.status == "sent"
    db.refresh(email)
    assert email.status == "sent"
    assert email.delivery_status == "provider_accepted"
    assert email.sent_at is not None
    assert email.message_id == "provider-1"
    assert email.attempt_count == 1
    assert email.next_followup_at is None
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))
    assert db.scalar(select(EmailSendEvent).where(EmailSendEvent.event_type == "email_sent")) is not None


def test_eligibility_rejects_unapproved_campaign_email_research_opportunity_and_contacts(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    email.status = "draft"
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))

    email.status = "approved"
    campaign.campaign_approved_at = None
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))

    campaign.campaign_approved_at = sending.utcnow()
    research.review_status = "draft"
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))

    research.review_status = "approved"
    opportunity.status = "draft"
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))

    opportunity.status = "approved"
    contact.contact_type = "company_inbox"
    contact.review_required = True
    contact.auto_send_eligible = False
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))


def test_suppression_and_unsubscribe_block_sending(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    sending.add_suppression(db, email=contact.email, reason="manual")
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))
    sending.remove_suppression(db, db.scalar(select(SuppressionRecord)).id)
    token = sending.ensure_unsubscribe_token(db, contact)
    sending.unsubscribe_by_token(db, token)
    db.refresh(contact)
    assert contact.status == "unsubscribed"
    row = db.scalar(select(SuppressionRecord).where(SuppressionRecord.reason == "unsubscribe"))
    assert row is not None
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, email))


def test_campaign_controls_queue_and_stop(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db, active=False)
    sending.approve_campaign(db, campaign)
    sending.queue_campaign(db, campaign.id)
    db.refresh(email)
    assert email.status == "queued"
    sending.start_campaign(db, campaign)
    db.refresh(campaign)
    assert campaign.status == "active"
    sending.pause_campaign(db, campaign)
    assert campaign.status == "paused"
    sending.resume_campaign(db, campaign)
    assert campaign.status == "active"
    sending.stop_campaign(db, campaign)
    db.refresh(email)
    assert email.status == "cancelled"
    assert campaign.status == "stopped"


def test_daily_limit_window_and_retry_backoff(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    campaign.daily_limit = 1
    db.commit()
    asyncio.run(sending.send_email(db, email))
    second_email = OutreachEmail(
        campaign_id=campaign.id,
        startup_id=startup.id,
        contact_id=contact.id,
        research_id=research.id,
        opportunity_id=opportunity.id,
        followup_index=1,
        recipient_email=contact.email,
        subject="Second",
        body="Second",
        status="approved",
        quality={"approval_allowed": True},
    )
    db.add(second_email)
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, second_email))

    campaign.daily_limit = 10
    campaign.send_window_start = "23:59"
    campaign.send_window_end = "23:59"
    db.commit()
    with pytest.raises(ValidationFailure):
        asyncio.run(sending.send_email(db, second_email))


def test_provider_failures_uncertain_and_retryable(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    FakeProvider.result = SendResult(False, "failed", error="temporary", retryable=True)
    attempt = asyncio.run(sending.send_email(db, email))
    db.refresh(email)
    assert email.status == "queued"
    assert email.next_attempt_at is not None
    assert attempt.status == "failed"

    email.status = "approved"
    email.delivery_uncertain = False
    db.commit()
    FakeProvider.result = SendResult(False, "uncertain", error="timeout", uncertain=True)
    asyncio.run(sending.send_email(db, email))
    db.refresh(email)
    assert email.status == "failed"
    assert email.delivery_uncertain is True
    with pytest.raises(UnsafeOperation):
        asyncio.run(sending.send_email(db, email))


def test_reply_bounce_and_followup_cancellation(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    asyncio.run(sending.send_email(db, email))
    campaign.followups_enabled = True
    db.commit()
    sending.mark_replied(db, contact, message_id="reply-1", summary="Interested")
    db.refresh(email)
    assert email.status == "replied"
    assert contact.replied_at is not None

    second_campaign, sc, sr, so, second_contact, second_email = setup(db)
    asyncio.run(sending.send_email(db, second_email))
    sending.mark_bounced(db, second_email, bounce_type="hard", reason="mailbox does not exist")
    assert second_contact.status == "suppressed"
    assert db.scalar(
        select(SuppressionRecord).where(SuppressionRecord.reason == "hard_bounce")
    ) is not None


def test_provider_settings_never_return_secrets(client):
    response = client.put(
        "/api/founder-outreach/providers",
        json={
            "provider": "smtp",
            "sender_name": "Ada",
            "from_email": "ada@example.com",
            "smtp_host": "smtp.example.com",
            "smtp_username": "ada@example.com",
            "password": "super-secret-password",
        },
    )
    assert response.status_code == 200, response.text
    assert "super-secret-password" not in response.text
    public = client.get("/api/founder-outreach/providers")
    assert public.status_code == 200
    assert public.json()["has_smtp_password"] is True
    assert "super-secret-password" not in public.text


def test_unsubscribe_public_endpoint(client, db):
    campaign, startup, research, opportunity, contact, email = setup(db)
    token = sending.ensure_unsubscribe_token(db, contact)
    db.commit()
    page = client.get(f"/api/founder-outreach/unsubscribe/{token}")
    assert page.status_code == 200
    assert "Unsubscribe" in page.text
    action = client.post(f"/api/founder-outreach/unsubscribe/{token}")
    assert action.status_code == 200
    db.refresh(contact)
    assert contact.status == "unsubscribed"
    assert db.scalar(select(SuppressionRecord).where(SuppressionRecord.reason == "unsubscribe")) is not None


def test_analytics_and_queue_api(client, db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    asyncio.run(sending.send_email(db, email))
    analytics = client.get(f"/api/founder-outreach/campaigns/{campaign.id}/analytics")
    assert analytics.status_code == 200
    assert analytics.json()["counts"]["sent"] == 1
    queue = client.get(f"/api/founder-outreach/campaigns/{campaign.id}/queue")
    assert queue.status_code == 200
    assert queue.json()[0]["status"] == "sent"
    activity = client.get(f"/api/founder-outreach/campaigns/{campaign.id}/activity")
    assert activity.status_code == 200

def test_auto_send_tick_respects_pause_and_sends_one(db, monkeypatch):
    install_provider(monkeypatch)
    campaign, startup, research, opportunity, contact, email = setup(db)
    campaign.auto_send = True
    db.commit()
    sending.queue_email(db, email)
    paused = sending.pause_campaign(db, campaign)
    assert paused.status == "paused"
    result = asyncio.run(sending.execute_campaign_tick(db))
    assert result["sent"] == 0
    sending.resume_campaign(db, campaign)
    result = asyncio.run(sending.execute_campaign_tick(db))
    assert result["sent"] == 1
    db.refresh(email)
    assert email.status == "sent"

def test_manual_gmail_web_mark_sent(db):
    campaign, startup, research, opportunity, contact, email = setup(db)
    updated = sending.mark_sent_manual(db, email)
    assert updated.status == "sent"
    assert updated.delivery_status == "manual_gmail_web"
    assert updated.sent_at is not None
    assert updated.error == ""
    with pytest.raises(UnsafeOperation):
        sending.mark_sent_manual(db, updated)
