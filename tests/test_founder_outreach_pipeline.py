from __future__ import annotations

from app.core.timeutils import utcnow
from app.db.models import FounderContact, OutreachCampaign, OutreachEmail, Startup
from app.services.founder_outreach.pipeline import _select_startups_for_prepare


def make_startup(db, campaign, number: int) -> Startup:
    startup = Startup(
        campaign_id=campaign.id,
        name=f"Startup {number}",
        normalized_name=f"startup {number}",
        dedupe_key=f"startup-{number}",
    )
    db.add(startup)
    db.flush()
    db.add(
        FounderContact(
            campaign_id=campaign.id,
            startup_id=startup.id,
            name=f"Founder {number}",
            founder_names=[f"Founder {number}"],
            email=f"founder{number}@example.com",
            contact_type="founder",
            status="eligible",
            review_required=False,
            auto_send_eligible=True,
        )
    )
    db.flush()
    return startup


def test_prepare_selection_skips_already_emailed_startups_and_moves_forward(db):
    campaign = OutreachCampaign(name="Pipeline queue", auto_send=False)
    db.add(campaign)
    db.flush()
    first = make_startup(db, campaign, 1)
    second = make_startup(db, campaign, 2)
    contact = db.query(FounderContact).filter(FounderContact.startup_id == first.id).one()
    db.add(
        OutreachEmail(
            campaign_id=campaign.id,
            startup_id=first.id,
            contact_id=contact.id,
            followup_index=0,
            recipient_email=contact.email,
            status="sent",
            sent_at=utcnow(),
        )
    )
    db.commit()

    selected = _select_startups_for_prepare(db, campaign, 10)
    assert [startup.id for startup in selected] == [second.id]
