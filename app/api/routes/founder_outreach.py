from __future__ import annotations

import csv
import io
import json
import secrets
import time
from urllib.parse import urlencode
from datetime import date
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response as FastAPIResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, UnsafeOperation, ValidationFailure
from app.core.timeutils import iso
from app.db.models import (
    EmailSendAttempt,
    FounderContact,
    OpportunityMatch,
    OutreachCampaign,
    OutreachEmail,
    OutreachImportBatch,
    SuppressionRecord,
    Startup,
)
from app.db.session import get_db
from app.schemas.founder_outreach import (
    ApproveEmailRequest,
    BulkSuppressionRequest,
    CampaignExecutionUpdate,
    EmailSendRequest,
    MarkBounceRequest,
    MarkSentManualRequest,
    PrepareCampaignRequest,
    MarkReplyRequest,
    ProviderSettingsUpdate,
    ReconcileRequest,
    SuppressionCreate,
    TestEmailRequest,
    ApproveOpportunityRequest,
    ApproveResearchRequest,
    BatchEmailGenerateRequest,
    BatchOpportunityRequest,
    BatchResearchRequest,
    BulkApproveRequest,
    CampaignCreate,
    CampaignUpdate,
    ContactUpdate,
    FounderEmailGenerateRequest,
    FounderEmailUpdate,
    OpportunityProfileUpdate,
    OpportunityUpdate,
    RejectEmailRequest,
    RejectOpportunityRequest,
    ResearchUpdate,
)
from app.services import textutils
from app.services.activity import log_activity
from app.services.founder_outreach import analytics as analytics_service
from app.services.founder_outreach import email_generation as email_service
from app.services.founder_outreach import followups as followup_service
from app.services.founder_outreach import imports as import_service
from app.services.founder_outreach import provider_settings
from app.services.founder_outreach import sending as sending_service
from app.services.founder_outreach.email_providers.base import EmailMessage
from app.services.founder_outreach.email_providers.factory import build_provider
from app.services.founder_outreach import opportunity_matching as opportunity_service
from app.services.founder_outreach import pipeline as pipeline_service
from app.services.founder_outreach import opportunity_settings
from app.services.founder_outreach import research as research_service

router = APIRouter(prefix="/api/founder-outreach", tags=["founder-outreach"])


def _mapping_from_form(value: str | None) -> dict | None:
    if not value or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValidationFailure("Column mapping must be valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValidationFailure("Column mapping must be a JSON object.")
    return parsed


def _campaign_or_404(db: Session, campaign_id: int) -> OutreachCampaign:
    campaign = db.get(OutreachCampaign, campaign_id)
    if campaign is None:
        raise NotFoundError("Outreach campaign not found.")
    return campaign


def _startup_or_404(db: Session, startup_id: int) -> Startup:
    startup = db.get(Startup, startup_id)
    if startup is None:
        raise NotFoundError("Startup not found.")
    return startup


def _contact_or_404(db: Session, contact_id: int) -> FounderContact:
    contact = db.get(FounderContact, contact_id)
    if contact is None:
        raise NotFoundError("Founder contact not found.")
    return contact


@router.post("/imports/preview")
async def preview_import(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
) -> dict:
    content = await file.read()
    return import_service.preview_spreadsheet(
        file.filename or "import.csv",
        content,
        _mapping_from_form(mapping),
    )


@router.post("/imports", status_code=201)
async def create_import(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    campaign_id: str | None = Form(None),
    campaign_name: str | None = Form(None),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    parsed_campaign_id = None
    if campaign_id and campaign_id.strip():
        try:
            parsed_campaign_id = int(campaign_id)
        except ValueError as exc:
            raise ValidationFailure("Campaign ID must be a number.") from exc
    return import_service.import_spreadsheet(
        db,
        filename=file.filename or "import.csv",
        content=content,
        mapping=_mapping_from_form(mapping),
        campaign_id=parsed_campaign_id,
        campaign_name=campaign_name,
    )


@router.get("/imports")
def list_imports(
    campaign_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(OutreachImportBatch).order_by(OutreachImportBatch.id.desc())
    if campaign_id is not None:
        query = query.where(OutreachImportBatch.campaign_id == campaign_id)
    rows = db.scalars(query.limit(limit)).all()
    return [import_service.serialize_batch(row) for row in rows]


@router.get("/campaigns")
def list_campaigns(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(OutreachCampaign).order_by(OutreachCampaign.id.desc())).all()
    return [import_service.serialize_campaign(row) for row in rows]


@router.post("/campaigns", status_code=201)
def create_campaign(payload: CampaignCreate, db: Session = Depends(get_db)) -> dict:
    name = textutils.normalize_ws(payload.name)[:200]
    if not name:
        raise ValidationFailure("Campaign name is required.")
    if db.scalar(select(OutreachCampaign).where(OutreachCampaign.name == name)):
        raise ValidationFailure("A campaign with that name already exists.")
    campaign = OutreachCampaign(
        name=name,
        daily_limit=payload.daily_limit,
        min_interval_seconds=payload.min_interval_seconds,
        max_interval_seconds=payload.max_interval_seconds,
        send_window_start=payload.send_window_start,
        send_window_end=payload.send_window_end,
        timezone=payload.timezone,
        weekdays_only=payload.weekdays_only,
        include_company_inboxes=payload.include_company_inboxes,
        include_team_members=payload.include_team_members,
        min_personalization_score=payload.min_personalization_score,
        rules=payload.rules,
        auto_send=False,
    )
    db.add(campaign)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ValidationFailure("A campaign with that name already exists.") from exc
    db.refresh(campaign)
    log_activity(
        db,
        "founder_outreach_campaign_created",
        f"Created founder outreach campaign '{campaign.name}'.",
        meta={"campaign_id": campaign.id},
    )
    return import_service.serialize_campaign(campaign)


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: int, db: Session = Depends(get_db)) -> dict:
    return import_service.serialize_campaign(_campaign_or_404(db, campaign_id))


@router.patch("/campaigns/{campaign_id}")
def update_campaign(
    campaign_id: int, payload: CampaignUpdate, db: Session = Depends(get_db)
) -> dict:
    campaign = _campaign_or_404(db, campaign_id)
    values = payload.model_dump(exclude_unset=True)
    if "name" in values:
        name = textutils.normalize_ws(values["name"] or "")[:200]
        if not name:
            raise ValidationFailure("Campaign name is required.")
        duplicate = db.scalar(
            select(OutreachCampaign).where(
                OutreachCampaign.name == name, OutreachCampaign.id != campaign.id
            )
        )
        if duplicate:
            raise ValidationFailure("A campaign with that name already exists.")
        values["name"] = name
    if "min_interval_seconds" in values and "max_interval_seconds" in values:
        if values["min_interval_seconds"] > values["max_interval_seconds"]:
            raise ValidationFailure(
                "Minimum interval cannot be greater than maximum interval."
            )
    for key, value in values.items():
        setattr(campaign, key, value)
    db.commit()
    db.refresh(campaign)
    return import_service.serialize_campaign(campaign)


@router.get("/startups")
def list_startups(
    campaign_id: int | None = None,
    research_status: str | None = None,
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(Startup).order_by(Startup.id.desc())
    if campaign_id is not None:
        query = query.where(Startup.campaign_id == campaign_id)
    if research_status:
        query = query.where(Startup.research_status == research_status)
    rows = db.scalars(query.limit(limit)).all()
    return [import_service.serialize_startup(row) for row in rows]


@router.get("/startups/{startup_id}")
def get_startup(startup_id: int, db: Session = Depends(get_db)) -> dict:
    startup = _startup_or_404(db, startup_id)
    contacts = db.scalars(
        select(FounderContact)
        .where(FounderContact.startup_id == startup.id)
        .order_by(FounderContact.id)
    ).all()
    return {
        **import_service.serialize_startup(startup),
        "raw_row": startup.raw_row or {},
        "contacts": [import_service.serialize_contact(row) for row in contacts],
    }


@router.get("/contacts")
def list_contacts(
    campaign_id: int | None = None,
    startup_id: int | None = None,
    contact_type: str | None = None,
    auto_send_eligible: bool | None = None,
    review_required: bool | None = None,
    limit: int = Query(1000, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(FounderContact).order_by(FounderContact.id.desc())
    if campaign_id is not None:
        query = query.where(FounderContact.campaign_id == campaign_id)
    if startup_id is not None:
        query = query.where(FounderContact.startup_id == startup_id)
    if contact_type:
        query = query.where(FounderContact.contact_type == contact_type)
    if auto_send_eligible is not None:
        query = query.where(FounderContact.auto_send_eligible == auto_send_eligible)
    if review_required is not None:
        query = query.where(FounderContact.review_required == review_required)
    rows = db.scalars(query.limit(limit)).all()
    return [import_service.serialize_contact(row) for row in rows]


@router.patch("/contacts/{contact_id}")
def update_contact(
    contact_id: int, payload: ContactUpdate, db: Session = Depends(get_db)
) -> dict:
    contact = _contact_or_404(db, contact_id)
    values = payload.model_dump(exclude_unset=True)
    if "name" in values:
        contact.name = textutils.normalize_ws(values["name"] or "")[:300]
        if contact.name and not values.get("founder_names"):
            contact.founder_names = [contact.name]
    if "founder_names" in values:
        names = import_service.split_founder_names(
            ", ".join(values["founder_names"] or [])
        )
        contact.founder_names = names
        if names and not contact.name:
            contact.name = names[0][:300]
    if "contact_type" in values:
        allowed = {"founder", "company_inbox", "team_member", "unknown"}
        if values["contact_type"] not in allowed:
            raise ValidationFailure(
                "Contact type must be founder, company_inbox, team_member or unknown."
            )
        contact.contact_type = values["contact_type"]
        contact.role = values["contact_type"]
    if "linkedin" in values:
        contact.linkedin = textutils.normalize_ws(values["linkedin"] or "")[:1000]
    if "country" in values:
        contact.country = textutils.normalize_ws(values["country"] or "")[:120]
    if "timezone" in values:
        contact.timezone = textutils.normalize_ws(values["timezone"] or "")[:80]
    if "notes" in values:
        contact.notes = (values["notes"] or "")[:4000]
    contact.review_required = (
        contact.contact_type != "founder" or not contact.founder_names
    )
    contact.auto_send_eligible = (
        contact.contact_type == "founder" and bool(contact.founder_names)
    )
    contact.status = "needs_review" if contact.review_required else "eligible"
    db.commit()
    db.refresh(contact)
    log_activity(
        db,
        "founder_outreach_contact_updated",
        f"Updated founder contact {contact.email}.",
        meta={"contact_id": contact.id, "startup_id": contact.startup_id},
    )
    return import_service.serialize_contact(contact)


@router.get("/overview")
def overview(campaign_id: int | None = None, db: Session = Depends(get_db)) -> dict:
    startup_query = select(Startup)
    contact_query = select(FounderContact)
    if campaign_id is not None:
        startup_query = startup_query.where(Startup.campaign_id == campaign_id)
        contact_query = contact_query.where(FounderContact.campaign_id == campaign_id)
    startups = db.scalars(startup_query).all()
    contacts = db.scalars(contact_query).all()
    opportunity_query = select(OpportunityMatch)
    if campaign_id is not None:
        opportunity_query = opportunity_query.join(
            Startup, Startup.id == OpportunityMatch.startup_id
        ).where(Startup.campaign_id == campaign_id)
    opportunities = db.scalars(opportunity_query).all()
    return {
        "startups_imported": len(startups),
        "research_completed": sum(
            1 for row in startups if row.research_status == "completed"
        ),
        "founders_identified": sum(
            1 for row in contacts if row.contact_type == "founder"
        ),
        "company_inboxes": sum(
            1 for row in contacts if row.contact_type == "company_inbox"
        ),
        "team_members": sum(
            1 for row in contacts if row.contact_type == "team_member"
        ),
        "needs_review": sum(1 for row in contacts if row.review_required),
        "auto_send_eligible": sum(
            1 for row in contacts if row.auto_send_eligible
        ),
        "contacts_total": len(contacts),
        "opportunities_total": len(opportunities),
        "opportunities_primary": sum(1 for row in opportunities if row.is_primary),
        "opportunities_approved": sum(1 for row in opportunities if row.status == "approved"),
        "opportunities_needs_review": sum(1 for row in opportunities if row.status == "needs_review"),
        "no_strong_match_startups": sum(
            1 for row in startups if row.opportunity_status == "no_strong_match"
        ),
        "last_import_at": iso(
            max((row.created_at for row in startups), default=None)
        ),
    }

@router.get("/research")
def list_research(
    campaign_id: int | None = None,
    status: str | None = None,
    review_status: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> list[dict]:
    from app.db.models import StartupResearch

    query = select(StartupResearch).order_by(StartupResearch.id.desc())
    if campaign_id is not None:
        query = query.join(Startup, Startup.id == StartupResearch.startup_id).where(
            Startup.campaign_id == campaign_id
        )
    if status:
        query = query.where(StartupResearch.status == status)
    if review_status:
        query = query.where(StartupResearch.review_status == review_status)
    rows = db.scalars(query.limit(limit)).all()
    return [research_service.serialize_research(row) for row in rows]


@router.post("/startups/{startup_id}/research")
async def research_startup(
    startup_id: int,
    force: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    startup = _startup_or_404(db, startup_id)
    result = await research_service.research_startup(db, startup, force=force)
    return {
        **research_service.serialize_research(result["research"]),
        "unchanged": result["unchanged"],
        "discovery": {
            "status": result["discovery"].get("status"),
            "errors": result["discovery"].get("errors", []),
            "base_url": result["discovery"].get("base_url", ""),
        },
    }


@router.post("/research/batch")
async def research_batch(payload: BatchResearchRequest, db: Session = Depends(get_db)) -> dict:
    startups: list[Startup] = []
    if payload.startup_ids:
        for startup_id in payload.startup_ids:
            startup = db.get(Startup, startup_id)
            if startup is not None:
                startups.append(startup)
    elif payload.campaign_id is not None:
        startups = list(
            db.scalars(
                select(Startup)
                .where(Startup.campaign_id == payload.campaign_id)
                .order_by(Startup.id)
            ).all()
        )
    if not startups:
        raise ValidationFailure("Select startup IDs or a campaign with imported startups.")
    results = []
    for startup in startups:
        try:
            result = await research_service.research_startup(
                db, startup, force=payload.force
            )
            results.append(
                {
                    "startup_id": startup.id,
                    "startup_name": startup.name,
                    "ok": True,
                    "unchanged": result["unchanged"],
                    "research": research_service.serialize_research(result["research"]),
                    "discovery": {
                        "status": result["discovery"].get("status"),
                        "errors": result["discovery"].get("errors", []),
                    },
                }
            )
        except Exception as exc:  # noqa: BLE001 - isolate one startup
            startup.research_status = "failed"
            db.commit()
            results.append(
                {
                    "startup_id": startup.id,
                    "startup_name": startup.name,
                    "ok": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
            )
    return {
        "attempted": len(startups),
        "completed": sum(1 for item in results if item["ok"]),
        "failed": sum(1 for item in results if not item["ok"]),
        "results": results,
    }


@router.get("/startups/{startup_id}/research")
def get_startup_research(
    startup_id: int,
    include_pages: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    _startup_or_404(db, startup_id)
    research = research_service.latest_research(db, startup_id)
    if research is None:
        raise NotFoundError("Research has not been run for this startup.")
    return research_service.serialize_research(research, include_pages=include_pages)


@router.get("/research/{research_id}")
def get_research(
    research_id: int,
    include_pages: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    from app.db.models import StartupResearch

    research = db.get(StartupResearch, research_id)
    if research is None:
        raise NotFoundError("Research not found.")
    return research_service.serialize_research(research, include_pages=include_pages)


@router.get("/research/{research_id}/evidence")
def get_research_evidence(research_id: int, db: Session = Depends(get_db)) -> dict:
    from app.db.models import StartupResearch

    research = db.get(StartupResearch, research_id)
    if research is None:
        raise NotFoundError("Research not found.")
    findings = research.findings or {}
    return {
        "research_id": research.id,
        "startup_id": research.startup_id,
        "evidence": research.evidence or [],
        "rejected_evidence": findings.get("rejected_evidence", []),
        "page_errors": findings.get("page_errors", []),
    }


@router.patch("/research/{research_id}")
def edit_research(
    research_id: int, payload: ResearchUpdate, db: Session = Depends(get_db)
) -> dict:
    from app.db.models import StartupResearch

    research = db.get(StartupResearch, research_id)
    if research is None:
        raise NotFoundError("Research not found.")
    updated = research_service.apply_manual_update(db, research, payload)
    return research_service.serialize_research(updated)


@router.post("/research/{research_id}/approve")
def approve_research(
    research_id: int,
    payload: ApproveResearchRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    from app.db.models import StartupResearch

    research = db.get(StartupResearch, research_id)
    if research is None:
        raise NotFoundError("Research not found.")
    approved = research_service.approve_research(
        db, research, notes=(payload.notes if payload else "")
    )
    return research_service.serialize_research(approved)


@router.post("/research/{research_id}/retry")
async def retry_research(
    research_id: int,
    db: Session = Depends(get_db),
) -> dict:
    from app.db.models import StartupResearch

    research = db.get(StartupResearch, research_id)
    if research is None:
        raise NotFoundError("Research not found.")
    startup = _startup_or_404(db, research.startup_id)
    result = await research_service.research_startup(db, startup, force=True)
    return {
        **research_service.serialize_research(result["research"]),
        "unchanged": result["unchanged"],
        "discovery": {
            "status": result["discovery"].get("status"),
            "errors": result["discovery"].get("errors", []),
        },
    }

def _opportunity_or_404(db: Session, opportunity_id: int) -> OpportunityMatch:
    opportunity = db.get(OpportunityMatch, opportunity_id)
    if opportunity is None:
        raise NotFoundError("Opportunity not found.")
    return opportunity


@router.get("/settings/opportunity-profile")
def get_opportunity_profile(db: Session = Depends(get_db)) -> dict:
    return opportunity_settings.get_opportunity_profile(db)


@router.put("/settings/opportunity-profile")
def save_opportunity_profile(
    payload: OpportunityProfileUpdate, db: Session = Depends(get_db)
) -> dict:
    return opportunity_settings.save_opportunity_profile(db, payload)


@router.post("/startups/{startup_id}/opportunities")
async def generate_startup_opportunities(
    startup_id: int,
    force: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    startup = _startup_or_404(db, startup_id)
    result = await opportunity_service.generate_opportunities(db, startup, force=force)
    return {
        "status": result["status"],
        "error": result["error"],
        "unchanged": result["unchanged"],
        "startup": import_service.serialize_startup(result["startup"]),
        "research_id": result["research"].id if result["research"] else None,
        "opportunities": [
            opportunity_service.serialize_opportunity(row)
            for row in result["opportunities"]
        ],
    }


@router.post("/startups/{startup_id}/opportunities/regenerate")
async def regenerate_startup_opportunities(
    startup_id: int, db: Session = Depends(get_db)
) -> dict:
    startup = _startup_or_404(db, startup_id)
    result = await opportunity_service.generate_opportunities(db, startup, force=True)
    return {
        "status": result["status"],
        "error": result["error"],
        "unchanged": result["unchanged"],
        "startup": import_service.serialize_startup(result["startup"]),
        "research_id": result["research"].id if result["research"] else None,
        "opportunities": [
            opportunity_service.serialize_opportunity(row)
            for row in result["opportunities"]
        ],
    }


@router.post("/opportunities/generate")
async def generate_opportunities_batch(
    payload: BatchOpportunityRequest, db: Session = Depends(get_db)
) -> dict:
    startups: list[Startup] = []
    if payload.startup_ids:
        for startup_id in payload.startup_ids:
            startup = db.get(Startup, startup_id)
            if startup is not None:
                startups.append(startup)
    elif payload.campaign_id is not None:
        startups = list(
            db.scalars(
                select(Startup)
                .where(Startup.campaign_id == payload.campaign_id)
                .order_by(Startup.id)
            ).all()
        )
    if not startups:
        raise ValidationFailure("Select startup IDs or a campaign with startups.")
    results = []
    for startup in startups:
        try:
            result = await opportunity_service.generate_opportunities(
                db, startup, force=payload.force
            )
            results.append(
                {
                    "startup_id": startup.id,
                    "startup_name": startup.name,
                    "ok": result["status"] != "failed",
                    "status": result["status"],
                    "error": result["error"],
                    "unchanged": result["unchanged"],
                    "opportunities": [
                        opportunity_service.serialize_opportunity(row)
                        for row in result["opportunities"]
                    ],
                }
            )
        except Exception as exc:  # noqa: BLE001 - isolate one startup
            startup.opportunity_status = "failed"
            startup.opportunity_error = f"{type(exc).__name__}: {str(exc)[:300]}"
            db.commit()
            results.append(
                {
                    "startup_id": startup.id,
                    "startup_name": startup.name,
                    "ok": False,
                    "status": "failed",
                    "error": startup.opportunity_error,
                    "opportunities": [],
                }
            )
    return {
        "attempted": len(startups),
        "completed": sum(1 for item in results if item["ok"]),
        "failed": sum(1 for item in results if not item["ok"]),
        "results": results,
    }


@router.get("/opportunities")
def list_opportunities(
    campaign_id: int | None = None,
    startup_id: int | None = None,
    status: str | None = None,
    is_primary: bool | None = None,
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(OpportunityMatch).order_by(
        OpportunityMatch.overall_score.desc(), OpportunityMatch.id
    )
    if campaign_id is not None or startup_id is not None:
        query = query.join(Startup, Startup.id == OpportunityMatch.startup_id)
    if campaign_id is not None:
        query = query.where(Startup.campaign_id == campaign_id)
    if startup_id is not None:
        query = query.where(OpportunityMatch.startup_id == startup_id)
    if status:
        query = query.where(OpportunityMatch.status == status)
    if is_primary is not None:
        query = query.where(OpportunityMatch.is_primary == is_primary)
    rows = db.scalars(query.limit(limit)).all()
    return [opportunity_service.serialize_opportunity(row) for row in rows]


@router.get("/startups/{startup_id}/opportunities")
def get_startup_opportunities(
    startup_id: int,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    startup = _startup_or_404(db, startup_id)
    query = (
        select(OpportunityMatch)
        .where(OpportunityMatch.startup_id == startup_id)
        .order_by(OpportunityMatch.overall_score.desc(), OpportunityMatch.id)
    )
    if status:
        query = query.where(OpportunityMatch.status == status)
    rows = db.scalars(query).all()
    return {
        "startup": import_service.serialize_startup(startup),
        "status": startup.opportunity_status,
        "error": startup.opportunity_error,
        "opportunities": [
            opportunity_service.serialize_opportunity(row) for row in rows
        ],
    }


@router.get("/opportunities/{opportunity_id}")
def get_opportunity(opportunity_id: int, db: Session = Depends(get_db)) -> dict:
    return opportunity_service.serialize_opportunity(
        _opportunity_or_404(db, opportunity_id)
    )


@router.get("/opportunities/{opportunity_id}/evidence")
def get_opportunity_evidence(
    opportunity_id: int, db: Session = Depends(get_db)
) -> dict:
    opportunity = _opportunity_or_404(db, opportunity_id)
    return {
        "opportunity_id": opportunity.id,
        "startup_id": opportunity.startup_id,
        "research_id": opportunity.research_id,
        "evidence": opportunity.evidence or [],
        "scores": opportunity.scores or {},
        "duplicate_warning": opportunity.duplicate_warning,
    }


@router.patch("/opportunities/{opportunity_id}")
def edit_opportunity(
    opportunity_id: int,
    payload: OpportunityUpdate,
    db: Session = Depends(get_db),
) -> dict:
    opportunity = opportunity_service.update_opportunity(
        db, _opportunity_or_404(db, opportunity_id), payload
    )
    return opportunity_service.serialize_opportunity(opportunity)


@router.post("/opportunities/{opportunity_id}/approve")
def approve_opportunity(
    opportunity_id: int,
    payload: ApproveOpportunityRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    opportunity = opportunity_service.approve_opportunity(
        db,
        _opportunity_or_404(db, opportunity_id),
        notes=(payload.notes if payload else ""),
    )
    return opportunity_service.serialize_opportunity(opportunity)


@router.post("/opportunities/{opportunity_id}/reject")
def reject_opportunity(
    opportunity_id: int,
    payload: RejectOpportunityRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    opportunity = opportunity_service.reject_opportunity(
        db,
        _opportunity_or_404(db, opportunity_id),
        reason=(payload.reason if payload else ""),
    )
    return opportunity_service.serialize_opportunity(opportunity)

def _email_or_404(db: Session, email_id: int):
    from app.db.models import OutreachEmail

    email = db.get(OutreachEmail, email_id)
    if email is None:
        raise NotFoundError("Founder email not found.")
    return email


@router.post("/emails/generate")
async def generate_founder_email(
    payload: FounderEmailGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    result = await email_service.generate_email(
        db, payload.contact_id, force=payload.force
    )
    return {
        "status": result["status"],
        "error": result["error"],
        "email": email_service.serialize_email(db, result["email"]),
    }


@router.post("/emails/generate/batch")
async def generate_founder_email_batch(
    payload: BatchEmailGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    return await email_service.generate_emails_batch(
        db,
        campaign_id=payload.campaign_id,
        startup_ids=payload.startup_ids,
        contact_ids=payload.contact_ids,
        force=payload.force,
    )


@router.post("/campaigns/{campaign_id}/emails/generate")
async def generate_campaign_emails(
    campaign_id: int,
    force: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    _campaign_or_404(db, campaign_id)
    return await email_service.generate_emails_batch(
        db, campaign_id=campaign_id, force=force
    )


@router.get("/emails")
def list_founder_emails(
    campaign_id: int | None = None,
    startup_id: int | None = None,
    contact_id: int | None = None,
    status: str | None = None,
    min_score: int | None = None,
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> list[dict]:
    from app.db.models import OutreachEmail

    query = select(OutreachEmail).order_by(OutreachEmail.id.desc())
    if campaign_id is not None:
        query = query.where(OutreachEmail.campaign_id == campaign_id)
    if startup_id is not None:
        query = query.where(OutreachEmail.startup_id == startup_id)
    if contact_id is not None:
        query = query.where(OutreachEmail.contact_id == contact_id)
    if status:
        query = query.where(OutreachEmail.status == status)
    if min_score is not None:
        query = query.where(OutreachEmail.personalization_score >= min_score)
    rows = db.scalars(query.limit(limit)).all()
    return [email_service.serialize_email(db, row) for row in rows]


@router.get("/emails/{email_id}")
def get_founder_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    return email_service.serialize_email(db, _email_or_404(db, email_id))


@router.get("/emails/{email_id}/quality")
def get_founder_email_quality(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = _email_or_404(db, email_id)
    return {
        "email_id": email.id,
        "status": email.status,
        "score": email.personalization_score,
        "quality": email.quality or {},
        "quality_scores": email.quality_scores or {},
        "review_flags": email.review_flags or [],
        "issues": email.issues or [],
        "similarity_warning": email.similarity_warning,
        "generation_attempts": email.generation_attempts,
        "regeneration_history": email.regeneration_history or [],
    }


@router.get("/emails/{email_id}/preview")
def preview_founder_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = _email_or_404(db, email_id)
    body = email_service.serialize_email(db, email)
    return {
        "email_id": email.id,
        "to": email.recipient_email,
        "recipient_name": email.recipient_name,
        "subject": email.subject,
        "body": email.body,
        "status": email.status,
        "quality_score": email.personalization_score,
        "review_flags": email.review_flags or [],
        "startup_name": body.get("startup_name"),
        "founder_names": body.get("founder_names"),
    }


@router.patch("/emails/{email_id}")
def edit_founder_email(
    email_id: int, payload: FounderEmailUpdate, db: Session = Depends(get_db)
) -> dict:
    email = email_service.update_email(db, _email_or_404(db, email_id), payload)
    return email_service.serialize_email(db, email)


@router.post("/emails/{email_id}/regenerate")
async def regenerate_founder_email(
    email_id: int, db: Session = Depends(get_db)
) -> dict:
    email = _email_or_404(db, email_id)
    result = await email_service.generate_email(db, email.contact_id, force=True)
    return {
        "status": result["status"],
        "error": result["error"],
        "email": email_service.serialize_email(db, result["email"]),
    }


@router.post("/emails/{email_id}/approve")
def approve_founder_email(
    email_id: int,
    payload: ApproveEmailRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    email = email_service.approve_email(
        db,
        _email_or_404(db, email_id),
        notes=(payload.notes if payload else ""),
    )
    return email_service.serialize_email(db, email)


@router.post("/emails/{email_id}/reject")
def reject_founder_email(
    email_id: int,
    payload: RejectEmailRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    email = email_service.reject_email(
        db,
        _email_or_404(db, email_id),
        reason=(payload.reason if payload else ""),
    )
    return email_service.serialize_email(db, email)


@router.post("/emails/bulk-approve")
def bulk_approve_founder_emails(
    payload: BulkApproveRequest, db: Session = Depends(get_db)
) -> dict:
    return email_service.bulk_approve(
        db,
        payload.email_ids,
        confirm=payload.confirm,
        typed_confirmation=payload.typed_confirmation,
    )

# ---------------------------------------------------------------------------
# Phase 5: provider, campaign execution, sending, suppression and tracking
# ---------------------------------------------------------------------------

_UNSUB_RATE: dict[str, list[float]] = {}
_GMAIL_STATE: dict[str, float] = {}


def _rate_limited(request: Request, limit: int = 60, window: int = 60) -> bool:
    key = request.client.host if request.client else "unknown"
    now = time.time()
    values = [value for value in _UNSUB_RATE.get(key, []) if value > now - window]
    values.append(now)
    _UNSUB_RATE[key] = values
    return len(values) > limit


def _execution_payload(db: Session, campaign: OutreachCampaign) -> dict:
    emails = db.scalars(
        select(OutreachEmail).where(OutreachEmail.campaign_id == campaign.id)
    ).all()
    return {
        **import_service.serialize_campaign(campaign),
        "queue": {
            "approved": sum(1 for email in emails if email.status == "approved"),
            "queued": sum(1 for email in emails if email.status == "queued"),
            "scheduled": sum(1 for email in emails if email.status == "scheduled"),
            "sending": sum(1 for email in emails if email.status == "sending"),
            "sent": sum(1 for email in emails if email.sent_at is not None),
            "failed": sum(1 for email in emails if email.status == "failed"),
            "cancelled": sum(1 for email in emails if email.status == "cancelled"),
        },
        "provider": {
            "configured": provider_settings.public_settings(db)["configured"],
            "public": {
                key: value
                for key, value in provider_settings.public_settings(db).items()
                if key not in {"has_smtp_password", "has_gmail_client_secret", "has_gmail_refresh_token"}
            },
        },
    }


@router.get("/providers")
def get_email_provider(db: Session = Depends(get_db)) -> dict:
    return provider_settings.public_settings(db)


@router.put("/providers")
def save_email_provider(
    payload: ProviderSettingsUpdate, db: Session = Depends(get_db)
) -> dict:
    return provider_settings.save_settings(db, payload)




@router.get("/providers/gmail/authorize")
def gmail_authorize(db: Session = Depends(get_db)) -> dict:
    settings = provider_settings.get_settings(db)
    if not settings.get("gmail_client_id") or not settings.get("from_email"):
        raise ValidationFailure("Configure the Gmail client ID, sender email and client secret first.")
    from app.core.security import secret_store
    from app.services.founder_outreach.provider_settings import GMAIL_CLIENT_SECRET_REF

    if not secret_store.get(GMAIL_CLIENT_SECRET_REF):
        raise ValidationFailure("Configure the Gmail client secret first.")
    state = secrets.token_urlsafe(32)
    _GMAIL_STATE[state] = time.time() + 600
    params = {
        "client_id": settings["gmail_client_id"],
        "redirect_uri": settings.get("gmail_redirect_uri")
        or "http://127.0.0.1:8000/api/founder-outreach/providers/gmail/callback",
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/gmail.send",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return {
        "authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    }


@router.get("/providers/gmail/callback", include_in_schema=False)
async def gmail_callback(
    code: str = Query(""), state: str = Query(""), db: Session = Depends(get_db)
) -> HTMLResponse:
    expiry = _GMAIL_STATE.pop(state, 0)
    if not code or expiry < time.time():
        return HTMLResponse("<h1>Invalid or expired Gmail OAuth state</h1>", status_code=400)
    settings = provider_settings.get_settings(db)
    from app.core.security import secret_store
    from app.services.founder_outreach.provider_settings import (
        GMAIL_CLIENT_SECRET_REF,
        GMAIL_REFRESH_TOKEN_REF,
    )

    client_secret = secret_store.get(GMAIL_CLIENT_SECRET_REF)
    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.get("gmail_client_id", ""),
                "client_secret": client_secret or "",
                "redirect_uri": settings.get("gmail_redirect_uri")
                or "http://127.0.0.1:8000/api/founder-outreach/providers/gmail/callback",
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
    except httpx.HTTPError as exc:
        return HTMLResponse(f"<h1>Gmail OAuth exchange failed</h1><p>{type(exc).__name__}</p>", status_code=502)
    payload = response.json() if response.content else {}
    refresh_token = payload.get("refresh_token")
    if response.status_code != 200 or not refresh_token:
        return HTMLResponse("<h1>Gmail OAuth did not return a refresh token</h1>", status_code=400)
    secret_store.set(GMAIL_REFRESH_TOKEN_REF, refresh_token)
    return HTMLResponse("<h1>Gmail connected</h1><p>You can close this window and test the provider.</p>")


@router.post("/providers/test")
def test_email_provider(db: Session = Depends(get_db)) -> dict:
    provider = build_provider(db)
    ok, message = provider.test_connection()
    return {"ok": ok, "message": message, "provider": provider.name}


@router.post("/providers/test-email")
def send_provider_test_email(
    payload: TestEmailRequest, db: Session = Depends(get_db)
) -> dict:
    if not payload.confirm:
        raise ValidationFailure("Confirm the explicit test email action.")
    if not payload.to_email or "@" not in payload.to_email:
        raise ValidationFailure("Enter a valid test email address.")
    settings = provider_settings.get_settings(db)
    provider = build_provider(db)
    message = EmailMessage(
        to_email=payload.to_email.strip(),
        subject="AutoApply founder outreach provider test",
        body="This is an explicit provider test from AutoApply. No campaign email was sent.",
        from_email=settings.get("from_email", ""),
        from_name=settings.get("sender_name", ""),
        reply_to=settings.get("reply_to", ""),
    )
    result = provider.send(message)
    log_activity(
        db,
        "provider_test_email",
        f"Provider test email attempted to {payload.to_email}.",
        meta={"provider": provider.name, "accepted": result.ok, "error": result.error[:200]},
    )
    db.commit()
    if not result.ok:
        raise ValidationFailure(f"Test email was not accepted: {result.error[:300]}")
    return {"ok": True, "provider": provider.name, "message_id": result.provider_message_id}


@router.post("/campaigns/{campaign_id}/approve")
def approve_outreach_campaign(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    campaign = sending_service.approve_campaign(db, _campaign_or_404(db, campaign_id))
    return _execution_payload(db, campaign)


@router.post("/campaigns/{campaign_id}/start")
def start_outreach_campaign(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    campaign = sending_service.start_campaign(db, _campaign_or_404(db, campaign_id))
    return _execution_payload(db, campaign)


@router.post("/campaigns/{campaign_id}/pause")
def pause_outreach_campaign(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    campaign = sending_service.pause_campaign(db, _campaign_or_404(db, campaign_id))
    return _execution_payload(db, campaign)


@router.post("/campaigns/{campaign_id}/resume")
def resume_outreach_campaign(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    campaign = sending_service.resume_campaign(db, _campaign_or_404(db, campaign_id))
    return _execution_payload(db, campaign)


@router.post("/campaigns/{campaign_id}/stop")
def stop_outreach_campaign(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    campaign = sending_service.stop_campaign(db, _campaign_or_404(db, campaign_id))
    return _execution_payload(db, campaign)


@router.get("/campaigns/{campaign_id}/execution")
def get_campaign_execution(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    return _execution_payload(db, _campaign_or_404(db, campaign_id))


@router.patch("/campaigns/{campaign_id}/execution")
def update_campaign_execution(
    campaign_id: int, payload: CampaignExecutionUpdate, db: Session = Depends(get_db)
) -> dict:
    campaign = _campaign_or_404(db, campaign_id)
    values = payload.model_dump(exclude_unset=True)
    if values.get("auto_send") and not campaign.campaign_approved_at:
        raise ValidationFailure("Approve the campaign before enabling automatic sending.")
    if values.get("auto_send") and campaign.status == "stopped":
        raise ValidationFailure("A stopped campaign cannot be re-enabled.")
    if values.get("auto_send"):
        build_provider(db)
    if values.get("min_interval_seconds") is not None and values.get("max_interval_seconds") is not None:
        if values["min_interval_seconds"] > values["max_interval_seconds"]:
            raise ValidationFailure("Minimum interval cannot exceed maximum interval.")
    if "timezone" in values:
        try:
            ZoneInfo(values["timezone"] or "Africa/Mbabane")
        except Exception as exc:  # noqa: BLE001
            raise ValidationFailure("Timezone is invalid.") from exc
    if "start_date" in values:
        campaign.start_date = date.fromisoformat(values.pop("start_date")) if values.get("start_date") else None
    if "end_date" in values:
        campaign.end_date = date.fromisoformat(values.pop("end_date")) if values.get("end_date") else None
    if "send_days" in values:
        campaign.send_days = [
            str(day)[:3].lower() for day in values["send_days"] or []
        ]
    if "followup_delays" in values:
        campaign.followup_delays = [
            max(1, min(90, int(day))) for day in values["followup_delays"] or []
        ]
    for key in (
        "auto_send",
        "include_company_inboxes",
        "include_team_members",
        "daily_limit",
        "min_interval_seconds",
        "max_interval_seconds",
        "send_window_start",
        "send_window_end",
        "timezone",
        "max_contacts",
        "followups_enabled",
        "max_followups",
    ):
        if key in values and values[key] is not None:
            setattr(campaign, key, values[key])
    db.commit()
    db.refresh(campaign)
    return _execution_payload(db, campaign)




@router.post("/campaigns/{campaign_id}/prepare")
async def prepare_campaign(
    campaign_id: int,
    payload: PrepareCampaignRequest,
    db: Session = Depends(get_db),
) -> dict:
    return await pipeline_service.prepare_campaign(
        db,
        campaign_id,
        auto_approve_clean=payload.auto_approve_clean,
        max_startups=payload.max_startups,
    )


@router.get("/campaigns/{campaign_id}/queue")
def get_campaign_queue(
    campaign_id: int,
    status: str | None = None,
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> list[dict]:
    _campaign_or_404(db, campaign_id)
    query = (
        select(OutreachEmail)
        .where(OutreachEmail.campaign_id == campaign_id)
        .order_by(OutreachEmail.id.desc())
    )
    if status:
        query = query.where(OutreachEmail.status == status)
    rows = db.scalars(query.limit(limit)).all()
    return [
        {
            "id": email.id,
            "startup_id": email.startup_id,
            "contact_id": email.contact_id,
            "recipient_name": email.recipient_name,
            "recipient_email": email.recipient_email,
            "subject": email.subject,
            "status": email.status,
            "scheduled_at": email.scheduled_at.isoformat() if email.scheduled_at else None,
            "queued_at": email.queued_at.isoformat() if email.queued_at else None,
            "last_attempt_at": email.last_attempt_at.isoformat() if email.last_attempt_at else None,
            "next_attempt_at": email.next_attempt_at.isoformat() if email.next_attempt_at else None,
            "next_followup_at": email.next_followup_at.isoformat() if email.next_followup_at else None,
            "attempt_count": email.attempt_count,
            "delivery_status": email.delivery_status,
            "delivery_uncertain": email.delivery_uncertain,
            "score": email.personalization_score,
            "error": email.error,
            "followup_index": email.followup_index,
        }
        for email in rows
    ]


@router.get("/campaigns/{campaign_id}/analytics")
def get_campaign_analytics(
    campaign_id: int, db: Session = Depends(get_db)
) -> dict:
    return analytics_service.campaign_analytics(db, campaign_id)


@router.get("/campaigns/{campaign_id}/activity")
def get_campaign_activity(
    campaign_id: int,
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict]:
    return analytics_service.campaign_activity(db, campaign_id, limit=limit)


@router.get("/emails/{email_id}/sending-status")
def get_email_sending_status(
    email_id: int, db: Session = Depends(get_db)
) -> dict:
    email = _email_or_404(db, email_id)
    attempts = db.scalars(
        select(EmailSendAttempt)
        .where(EmailSendAttempt.email_id == email.id)
        .order_by(EmailSendAttempt.id.desc())
    ).all()
    return {
        "email_id": email.id,
        "status": email.status,
        "delivery_status": email.delivery_status,
        "delivery_uncertain": email.delivery_uncertain,
        "message_id": email.message_id,
        "attempt_count": email.attempt_count,
        "sent_at": email.sent_at.isoformat() if email.sent_at else None,
        "reply_detected_at": email.reply_detected_at.isoformat() if email.reply_detected_at else None,
        "bounce_type": email.bounce_type,
        "bounced_at": email.bounced_at.isoformat() if email.bounced_at else None,
        "error": email.error,
        "attempts": [
            {
                "attempt_no": attempt.attempt_no,
                "status": attempt.status,
                "provider": attempt.provider,
                "provider_message_id": attempt.provider_message_id,
                "error": attempt.error,
                "started_at": attempt.request_started_at.isoformat() if attempt.request_started_at else None,
                "completed_at": attempt.completed_at.isoformat() if attempt.completed_at else None,
            }
            for attempt in attempts
        ],
    }


@router.post("/emails/{email_id}/send")
async def send_founder_email_now(
    email_id: int, payload: EmailSendRequest, db: Session = Depends(get_db)
) -> dict:
    if not payload.confirm or payload.typed_confirmation.strip().upper() != "SEND":
        raise UnsafeOperation(
            "Sending requires the confirmation checkbox and typing SEND."
        )
    email = _email_or_404(db, email_id)
    await sending_service.send_email(db, email)
    return email_service.serialize_email(db, _email_or_404(db, email_id))




@router.post("/emails/{email_id}/mark-sent-manual")
def mark_founder_email_sent_manual(
    email_id: int,
    payload: MarkSentManualRequest,
    db: Session = Depends(get_db),
) -> dict:
    if not payload.confirm or payload.typed_confirmation.strip().upper() != "SENT":
        raise UnsafeOperation(
            "Manual sending requires confirmation and typing SENT. Nothing was marked."
        )
    email = sending_service.mark_sent_manual(
        db, _email_or_404(db, email_id), notes="Marked from founder email review."
    )
    return email_service.serialize_email(db, email)


@router.post("/emails/{email_id}/retry")
def retry_founder_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = _email_or_404(db, email_id)
    if email.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be retried.")
    if email.delivery_uncertain:
        raise UnsafeOperation("Reconcile the uncertain delivery before retrying.")
    email.status = "queued"
    email.next_attempt_at = None
    email.error = "Manual retry requested."
    db.commit()
    log_activity(
        db,
        "email_retried",
        f"Queued retry for email {email.id}.",
        meta={"campaign_id": email.campaign_id, "email_id": email.id},
    )
    return email_service.serialize_email(db, email)


@router.post("/emails/{email_id}/cancel")
def cancel_founder_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = sending_service.cancel_email(db, _email_or_404(db, email_id))
    return email_service.serialize_email(db, email)


@router.post("/emails/{email_id}/reconcile")
def reconcile_founder_email(
    email_id: int, payload: ReconcileRequest, db: Session = Depends(get_db)
) -> dict:
    email = sending_service.reconcile_uncertain(
        db, _email_or_404(db, email_id), delivered=payload.delivered, notes=payload.notes
    )
    return email_service.serialize_email(db, email)


@router.post("/contacts/{contact_id}/mark-replied")
def manually_mark_replied(
    contact_id: int, payload: MarkReplyRequest, db: Session = Depends(get_db)
) -> dict:
    contact = sending_service.mark_replied(
        db,
        _contact_or_404(db, contact_id),
        message_id=payload.message_id,
        summary=payload.summary,
    )
    return import_service.serialize_contact(contact)


@router.post("/contacts/{contact_id}/mark-bounced")
def manually_mark_bounced(
    contact_id: int, payload: MarkBounceRequest, db: Session = Depends(get_db)
) -> dict:
    contact = _contact_or_404(db, contact_id)
    email = db.scalar(
        select(OutreachEmail)
        .where(OutreachEmail.contact_id == contact.id, OutreachEmail.sent_at.is_not(None))
        .order_by(OutreachEmail.sent_at.desc())
    )
    if email is None:
        raise ValidationFailure("No sent email exists for this contact.")
    updated = sending_service.mark_bounced(
        db,
        email,
        bounce_type=payload.bounce_type,
        reason=payload.reason,
        message_id=payload.message_id,
    )
    return email_service.serialize_email(db, updated)


@router.get("/contacts/{contact_id}/timeline")
def contact_timeline(contact_id: int, db: Session = Depends(get_db)) -> dict:
    return analytics_service.contact_timeline(db, contact_id)


@router.get("/suppression")
def list_suppression(
    active: bool | None = True,
    query_text: str | None = None,
    limit: int = Query(1000, ge=1, le=5000),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(SuppressionRecord).order_by(SuppressionRecord.id.desc())
    if active is not None:
        query = query.where(SuppressionRecord.active == active)
    rows = db.scalars(query.limit(limit)).all()
    if query_text:
        needle = query_text.lower()
        rows = [
            row
            for row in rows
            if needle in (row.email or "").lower() or needle in (row.domain or "").lower()
        ]
    return [
        {
            "id": row.id,
            "email": row.email,
            "domain": row.domain,
            "scope": row.scope,
            "reason": row.reason,
            "source": row.source,
            "notes": row.notes,
            "active": row.active,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.post("/suppression", status_code=201)
def create_suppression(
    payload: SuppressionCreate, db: Session = Depends(get_db)
) -> dict:
    row = sending_service.add_suppression(
        db,
        email=payload.email,
        domain=payload.domain,
        reason=payload.reason,
        source=payload.source,
        notes=payload.notes,
    )
    return {"id": row.id, "email": row.email, "domain": row.domain, "reason": row.reason}


@router.delete("/suppression/{suppression_id}")
def unsuppress(
    suppression_id: int,
    confirm: str = Query(...),
    db: Session = Depends(get_db),
) -> dict:
    if confirm.strip().upper() != "UNSUPPRESS":
        raise ValidationFailure('Type "UNSUPPRESS" to confirm removal.')
    row = sending_service.remove_suppression(db, suppression_id)
    return {"id": row.id, "active": row.active}


@router.post("/suppression/import")
def import_suppression(
    payload: BulkSuppressionRequest, db: Session = Depends(get_db)
) -> dict:
    created = 0
    errors = []
    for entry in payload.entries:
        try:
            sending_service.add_suppression(
                db,
                email=str(entry.get("email") or ""),
                domain=str(entry.get("domain") or ""),
                reason=str(entry.get("reason") or "manual"),
                source="import",
                notes=str(entry.get("notes") or ""),
            )
            created += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{entry}: {str(exc)[:120]}")
    return {"created": created, "errors": errors[:50]}


@router.get("/suppression/export")
def export_suppression(db: Session = Depends(get_db)) -> FastAPIResponse:
    rows = db.scalars(
        select(SuppressionRecord).where(SuppressionRecord.active.is_(True)).order_by(SuppressionRecord.id)
    ).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["email", "domain", "scope", "reason", "source", "notes"])
    for row in rows:
        writer.writerow([row.email, row.domain, row.scope, row.reason, row.source, row.notes])
    return FastAPIResponse(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="founder-suppression.csv"'},
    )


@router.get("/followups")
def list_followups(
    campaign_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(OutreachEmail).where(OutreachEmail.followup_index > 0).order_by(OutreachEmail.id.desc())
    if campaign_id is not None:
        query = query.where(OutreachEmail.campaign_id == campaign_id)
    if status:
        query = query.where(OutreachEmail.status == status)
    rows = db.scalars(query).all()
    return [email_service.serialize_email(db, row) for row in rows]




@router.post("/emails/{email_id}/followup")
async def create_followup(
    email_id: int, force: bool = Query(False), db: Session = Depends(get_db)
) -> dict:
    result = await followup_service.generate_followup(db, email_id, force=force)
    return {
        "status": result["status"],
        "email": email_service.serialize_email(db, result["email"]),
    }


@router.post("/followups/{email_id}/cancel")
def cancel_followup(
    email_id: int, db: Session = Depends(get_db)
) -> dict:
    email = _email_or_404(db, email_id)
    if email.followup_index <= 0:
        raise ValidationFailure("This email is not a follow-up.")
    updated = sending_service.cancel_email(db, email, "Follow-up cancelled by user.")
    parent = db.get(OutreachEmail, email.parent_email_id) if email.parent_email_id else None
    if parent is not None:
        parent.next_followup_at = None
        db.commit()
    return email_service.serialize_email(db, updated)


@router.get("/unsubscribe/{token}", include_in_schema=False)
def unsubscribe_page(
    token: str, request: Request, db: Session = Depends(get_db)
) -> HTMLResponse:
    if _rate_limited(request):
        return HTMLResponse("<h1>Too many requests</h1>", status_code=429)
    contact = db.scalar(
        select(FounderContact).where(FounderContact.unsubscribe_token == token)
    )
    if contact is None:
        return HTMLResponse("<h1>Invalid or expired unsubscribe link</h1>", status_code=404)
    return HTMLResponse(
        "<html><body style='font-family:system-ui;max-width:620px;margin:60px auto'>"
        "<h1>Unsubscribe from founder outreach</h1>"
        "<p>Use the button below to stop all further outreach to this address.</p>"
        "<form method='post'><button type='submit' style='padding:12px 20px'>Unsubscribe</button></form>"
        "<p style='color:#666;font-size:13px'>No contact details are shown on this page.</p>"
        "</body></html>"
    )


@router.post("/unsubscribe/{token}", include_in_schema=False)
def unsubscribe_action(
    token: str, request: Request, db: Session = Depends(get_db)
) -> HTMLResponse:
    if _rate_limited(request):
        return HTMLResponse("<h1>Too many requests</h1>", status_code=429)
    try:
        sending_service.unsubscribe_by_token(db, token)
    except Exception:
        return HTMLResponse("<h1>Invalid or expired unsubscribe link</h1>", status_code=404)
    return HTMLResponse(
        "<html><body style='font-family:system-ui;max-width:620px;margin:60px auto'>"
        "<h1>Unsubscribed</h1><p>You will not receive further founder outreach.</p>"
        "</body></html>"
    )
