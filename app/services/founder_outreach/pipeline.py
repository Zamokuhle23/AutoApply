from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import FounderContact, OpportunityMatch, OutreachCampaign, OutreachEmail, Startup
from app.services.founder_outreach import email_generation, opportunity_matching, research as research_service




def _eligible_campaign_contacts(db: Session, campaign: OutreachCampaign, startup_id: int) -> list[FounderContact]:
    contacts = list(
        db.scalars(
            select(FounderContact).where(
                FounderContact.campaign_id == campaign.id,
                FounderContact.startup_id == startup_id,
            )
        ).all()
    )
    return [
        contact for contact in contacts
        if (
            contact.contact_type == "founder"
            and not contact.review_required
            and contact.auto_send_eligible
        )
        or (
            contact.contact_type == "company_inbox"
            and campaign.include_company_inboxes
        )
        or (
            contact.contact_type == "team_member"
            and campaign.include_team_members
        )
    ]


def _select_startups_for_prepare(
    db: Session, campaign: OutreachCampaign, limit: int
) -> list[Startup]:
    limit = max(1, min(int(limit or 10), 25))
    existing_contact_ids = set(
        db.scalars(
            select(OutreachEmail.contact_id).where(
                OutreachEmail.campaign_id == campaign.id,
                OutreachEmail.followup_index == 0,
            )
        ).all()
    )
    candidates: list[tuple[int, int, Startup]] = []
    for startup in db.scalars(
        select(Startup).where(Startup.campaign_id == campaign.id).order_by(Startup.id)
    ).all():
        eligible = _eligible_campaign_contacts(db, campaign, startup.id)
        if not eligible or all(contact.id in existing_contact_ids for contact in eligible):
            continue
        research = research_service.latest_research(db, startup.id)
        if research is not None and research.status in {"pending", "running"}:
            continue
        if research is None or research.status in {"failed", "blocked"}:
            priority = 0
        elif research.review_status != "approved":
            priority = 1
        else:
            priority = 2
        candidates.append((priority, startup.id, startup))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [startup for _, _, startup in candidates[:limit]]


async def prepare_campaign(
    db: Session,
    campaign_id: int,
    *,
    auto_approve_clean: bool = False,
    max_startups: int = 10,
) -> dict:
    campaign = db.get(OutreachCampaign, campaign_id)
    if campaign is None:
        raise NotFoundError("Campaign not found.")
    startups = _select_startups_for_prepare(db, campaign, max_startups)
    threshold = int(campaign.min_personalization_score or 80)
    results = []
    for startup in startups:
        row = {
            "startup_id": startup.id,
            "startup_name": startup.name,
            "research": "existing",
            "opportunity": "existing",
            "emails": [],
            "status": "ready",
            "notes": [],
        }
        research = research_service.latest_research(db, startup.id)
        if research is None or research.status in {"failed", "blocked"}:
            result = await research_service.research_startup(db, startup, force=True)
            research = result["research"]
            row["research"] = research.status
        elif research.status in {"pending", "running"}:
            row["notes"].append("Research is still running.")
            row["status"] = "needs_review"
            results.append(row)
            continue
        if research.review_status != "approved":
            clean = (
                research.status in {"completed", "partial"}
                and not (research.injection_flags or [])
                and float(research.confidence or 0) >= 0.55
            )
            if auto_approve_clean and clean:
                research = research_service.approve_research(
                    db, research, notes="Auto-approved as a clean research result."
                )
                row["research"] = "approved"
            else:
                row["notes"].append("Research needs review and approval.")
                row["status"] = "needs_review"
                results.append(row)
                continue
        opportunity = db.scalar(
            select(OpportunityMatch).where(
                OpportunityMatch.startup_id == startup.id,
                OpportunityMatch.status == "approved",
                OpportunityMatch.is_primary.is_(True),
            ).order_by(OpportunityMatch.id.desc())
        )
        if opportunity is None:
            generated = await opportunity_matching.generate_opportunities(db, startup, force=False)
            row["opportunity"] = generated.get("status", "unknown")
            candidates = generated.get("opportunities", [])
            best = max(candidates, key=lambda item: item.overall_score, default=None)
            if best is not None and auto_approve_clean and best.status == "draft" and best.overall_score >= threshold and not best.duplicate_warning:
                opportunity = opportunity_matching.approve_opportunity(
                    db, best, notes="Auto-approved as a clean opportunity match."
                )
                row["opportunity"] = "approved"
            else:
                row["notes"].append("Opportunity needs review and approval.")
                row["status"] = "needs_review"
                results.append(row)
                continue
        eligible = _eligible_campaign_contacts(db, campaign, startup.id)
        if not eligible:
            row["notes"].append("No eligible verified founder contacts.")
            row["status"] = "needs_review"
            results.append(row)
            continue
        for contact in eligible:
            existing = db.scalar(
                select(OutreachEmail).where(
                    OutreachEmail.campaign_id == campaign.id,
                    OutreachEmail.contact_id == contact.id,
                    OutreachEmail.followup_index == 0,
                )
            )
            if existing is None:
                generated = await email_generation.generate_email(db, contact.id, force=False)
                email = generated["email"]
                email_status = email.status
            else:
                email = existing
                email_status = existing.status
            if auto_approve_clean and email.status == "draft" and email.quality.get("approval_allowed"):
                email = email_generation.approve_email(
                    db, email, notes="Auto-approved after clean quality evaluation."
                )
                email_status = "approved"
            row["emails"].append(
                {"contact_id": contact.id, "email_id": email.id, "status": email_status}
            )
        if any(item["status"] not in {"approved", "sent"} for item in row["emails"]):
            row["status"] = "needs_review"
            row["notes"].append("One or more email drafts still need review.")
        results.append(row)
    return {
        "campaign_id": campaign.id,
        "auto_approve_clean": auto_approve_clean,
        "startups": results,
        "ready": sum(1 for row in results if row["status"] == "ready"),
        "needs_review": sum(1 for row in results if row["status"] == "needs_review"),
    }
