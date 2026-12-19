from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import (
    FOUNDER_EMAIL_QUALITY_SYSTEM,
    FOUNDER_EMAIL_QUALITY_USER,
    FOUNDER_EMAIL_SYSTEM,
    FOUNDER_EMAIL_USER,
    PROMPT_VERSIONS,
)
from app.ai.router import AIRouter
from app.core.errors import NotFoundError, ProviderError, UnsafeOperation, ValidationFailure
from app.core.security import wrap_untrusted
from app.core.timeutils import iso, utcnow
from app.db.models import (
    FounderContact,
    OpportunityMatch,
    OutreachCampaign,
    OutreachEmail,
    Startup,
    StartupResearch,
    SuppressionRecord,
)
from app.services import textutils
from app.services.activity import log_activity
from app.services.founder_outreach.email_quality import (
    combine_quality,
    deterministic_evaluate,
    word_count,
)
from app.services.founder_outreach.opportunity_matching import latest_approved_research
from app.services.founder_outreach.opportunity_settings import get_opportunity_profile
from app.services.founder_outreach.schemas import (
    FounderEmailDraft,
    FounderEmailQuality,
    FounderEmailUpdate,
)
from app.services.profile_service import get_profile, profile_data

MAX_ATTEMPTS = 3
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _approved_primary_opportunity(
    db: Session, startup_id: int
) -> OpportunityMatch | None:
    return db.scalar(
        select(OpportunityMatch)
        .where(
            OpportunityMatch.startup_id == startup_id,
            OpportunityMatch.status == "approved",
            OpportunityMatch.is_primary.is_(True),
        )
        .order_by(OpportunityMatch.id.desc())
    )


def _contact_eligibility(db: Session, contact: FounderContact) -> list[str]:
    issues = []
    campaign = db.get(OutreachCampaign, contact.campaign_id)
    startup = db.get(Startup, contact.startup_id)
    if campaign is None or startup is None:
        issues.append("Contact campaign or startup no longer exists.")
    if campaign is not None and startup is not None and startup.campaign_id != campaign.id:
        issues.append("Contact and startup belong to different campaigns.")
    if contact.contact_type == "founder":
        if contact.review_required:
            issues.append("Contact still requires identity review.")
        if not contact.founder_names:
            issues.append("Founder name is missing.")
        if not contact.auto_send_eligible:
            issues.append("Contact is not marked eligible for founder outreach.")
    elif contact.contact_type == "company_inbox":
        if campaign is None or not campaign.include_company_inboxes:
            issues.append("Company inboxes are disabled for this campaign.")
    elif contact.contact_type == "team_member":
        if campaign is None or not campaign.include_team_members:
            issues.append("Team-member contacts are disabled for this campaign.")
    else:
        issues.append("This contact type is not eligible for outreach.")
    if not contact.email or not EMAIL_RE.match(contact.email):
        issues.append("Contact email is invalid.")
    suppression = db.scalar(
        select(SuppressionRecord).where(
            SuppressionRecord.email == contact.email.lower(),
            SuppressionRecord.active.is_(True),
        )
    )
    if suppression is not None:
        issues.append("Contact is on the suppression list.")
    return issues


def _context(db: Session, contact_id: int) -> dict:
    contact = db.get(FounderContact, contact_id)
    if contact is None:
        raise NotFoundError("Founder contact not found.")
    campaign = db.get(OutreachCampaign, contact.campaign_id)
    startup = db.get(Startup, contact.startup_id)
    if campaign is None or startup is None:
        raise ValidationFailure("Contact campaign or startup no longer exists.")
    issues = _contact_eligibility(db, contact)
    if issues:
        raise ValidationFailure("; ".join(issues))
    research = latest_approved_research(db, startup.id)
    if research is None or research.status not in {"completed", "partial"}:
        raise ValidationFailure("Research must be completed before generating an email.")
    if research.review_status != "approved":
        raise ValidationFailure("Approve the research profile before generating an email.")
    opportunity = _approved_primary_opportunity(db, startup.id)
    if opportunity is None:
        raise ValidationFailure("Approve a primary opportunity before generating an email.")
    if opportunity.research_id and opportunity.research_id != research.id:
        linked = db.get(StartupResearch, opportunity.research_id)
        if linked is not None and linked.review_status == "approved":
            research = linked
        else:
            raise ValidationFailure(
                "The approved opportunity belongs to research that is no longer approved."
            )
    if not opportunity.evidence:
        raise ValidationFailure("The approved opportunity has no supporting evidence.")
    profile_row = get_profile(db)
    data = profile_data(profile_row)
    if not data.full_name.strip():
        raise ValidationFailure("Add your full name to the verified profile before generating an email.")
    capability_profile = get_opportunity_profile(db)
    sender = {
        "name": data.full_name.strip(),
        "headline": data.headline.strip(),
        "positioning": capability_profile.get("positioning", ""),
        "capabilities": capability_profile.get("capabilities") or [],
        "portfolio": data.portfolio.strip(),
        "projects": [
            {
                "name": project.name,
                "description": project.description,
                "url": project.url,
                "highlights": project.highlights,
            }
            for project in data.projects
            if project.name or project.description
        ][:10],
        "links": [value for value in (data.linkedin, data.github, data.portfolio) if value],
    }
    recipient_mode = (
        "founder" if contact.contact_type == "founder"
        else "company" if contact.contact_type == "company_inbox"
        else "team"
    )
    greeting_target = (
        ", ".join(contact.founder_names)
        if recipient_mode == "founder"
        else f"{startup.name} team"
    )
    return {
        "contact": contact,
        "campaign": campaign,
        "startup": startup,
        "research": research,
        "opportunity": opportunity,
        "profile": capability_profile,
        "sender": sender,
        "recipient_mode": recipient_mode,
        "greeting_target": greeting_target,
    }


def _other_bodies(
    db: Session, campaign_id: int, *, exclude_id: int | None = None
) -> list[str]:
    query = select(OutreachEmail).where(
        OutreachEmail.campaign_id == campaign_id,
        OutreachEmail.status != "rejected",
    )
    if exclude_id:
        query = query.where(OutreachEmail.id != exclude_id)
    return [row.body for row in db.scalars(query).all() if row.body]


def _research_payload(research: StartupResearch) -> dict:
    findings = research.findings or {}
    return {
        "description": research.description,
        "products": research.products or [],
        "customers": research.customers,
        "industries": findings.get("industries", []),
        "business_model": research.business_model,
        "value_proposition": research.value_proposition,
        "technology": research.technologies or [],
        "stage": research.growth_stage,
        "funding_context": research.funding_context,
        "growth_signals": research.growth_signals or [],
        "challenges": research.challenges or [],
    }


def _opportunity_payload(opportunity: OpportunityMatch) -> dict:
    return {
        "title": opportunity.title,
        "business_area": opportunity.business_area,
        "observed_context": opportunity.business_problem,
        "opportunity": opportunity.rationale,
        "proposed_contribution": opportunity.proposed_contribution,
        "expected_outcome": opportunity.expected_outcome,
        "why_skills_relevant": opportunity.why_skills_relevant,
        "introduction_angle": opportunity.introduction_angle,
        "scores": opportunity.scores or {},
    }


def _evidence_payload(opportunity: OpportunityMatch) -> list[dict]:
    return [
        {
            "id": item.get("id"),
            "url": item.get("url"),
            "page_title": item.get("page_title"),
            "quote": item.get("quote"),
            "confidence": item.get("confidence"),
        }
        for item in (opportunity.evidence or [])
    ]


def _selected_evidence(
    opportunity: OpportunityMatch, evidence_ids: list[str]
) -> list[dict]:
    allowed = {
        item.get("id"): item for item in (opportunity.evidence or []) if item.get("id")
    }
    return [
        allowed[evidence_id]
        for evidence_id in dict.fromkeys(evidence_ids)
        if evidence_id in allowed
    ]


def _generation_messages(
    context: dict, *, retry_instruction: str = ""
) -> list[dict]:
    contact = context["contact"]
    startup = context["startup"]
    research = context["research"]
    opportunity = context["opportunity"]
    profile = context["profile"]
    funding = " ".join(
        filter(
            None,
            [startup.funding_round, startup.funding_amount, startup.funding_date_text],
        )
    ) or "unknown"
    return [
        {"role": "system", "content": FOUNDER_EMAIL_SYSTEM},
        {
            "role": "user",
            "content": FOUNDER_EMAIL_USER.format(
                profile=json.dumps(context["sender"], ensure_ascii=False),
                portfolio=context["sender"].get("portfolio") or "NOT PROVIDED",
                projects=json.dumps(
                    context["sender"].get("projects") or [], ensure_ascii=False
                ),
                contact_names=context["greeting_target"],
                contact_email=contact.email,
                company=startup.name,
                recipient_type=context["recipient_mode"],
                recipient_guidance=(
                    "This is a shared company inbox. Greet the company team, never a founder by name."
                    if context["recipient_mode"] != "founder"
                    else "Address the named founder naturally."
                ),
                funding_context=funding,
                research=wrap_untrusted(
                    "approved_research",
                    json.dumps(_research_payload(research), ensure_ascii=False),
                    max_chars=25000,
                ),
                opportunity=wrap_untrusted(
                    "approved_opportunity",
                    json.dumps(_opportunity_payload(opportunity), ensure_ascii=False),
                    max_chars=12000,
                ),
                evidence=wrap_untrusted(
                    "opportunity_evidence",
                    json.dumps(_evidence_payload(opportunity), ensure_ascii=False),
                    max_chars=18000,
                ),
                retry_instruction=retry_instruction or "None.",
            ),
        },
    ]


def _quality_messages(draft: FounderEmailDraft, context: dict) -> list[dict]:
    contact = context["contact"]
    startup = context["startup"]
    research = context["research"]
    opportunity = context["opportunity"]
    return [
        {"role": "system", "content": FOUNDER_EMAIL_QUALITY_SYSTEM},
        {
            "role": "user",
            "content": FOUNDER_EMAIL_QUALITY_USER.format(
                profile=json.dumps(context["sender"], ensure_ascii=False),
                contact_names=context["greeting_target"],
                company=startup.name,
                recipient_type=context["recipient_mode"],
                research=wrap_untrusted(
                    "approved_research",
                    json.dumps(_research_payload(research), ensure_ascii=False),
                    max_chars=22000,
                ),
                opportunity=wrap_untrusted(
                    "approved_opportunity",
                    json.dumps(_opportunity_payload(opportunity), ensure_ascii=False),
                    max_chars=10000,
                ),
                evidence=wrap_untrusted(
                    "opportunity_evidence",
                    json.dumps(_evidence_payload(opportunity), ensure_ascii=False),
                    max_chars=16000,
                ),
                subject=draft.subject,
                body=draft.body,
            ),
        },
    ]




def _greeting_names(contact: FounderContact, startup_name: str = "") -> str:
    if contact.contact_type != "founder":
        return f"{startup_name} team".strip() or "team"
    names = contact.founder_names or ([contact.name] if contact.name else [])
    first_names = []
    for name in names:
        parts = str(name).strip().split()
        if parts:
            first_names.append(parts[0])
    if not first_names:
        return "there"
    if len(first_names) == 1:
        return first_names[0]
    if len(first_names) == 2:
        return f"{first_names[0]} and {first_names[1]}"
    return ", ".join(first_names[:-1]) + f" and {first_names[-1]}"


def _ensure_greeting(body: str, contact: FounderContact, startup_name: str = "") -> str:
    text = (body or "").strip()
    if not text:
        return text
    first_line = text.splitlines()[0].strip()
    if re.match(r"^(hi|hello|hey|dear)\b", first_line, re.I):
        return text
    names = _greeting_names(contact, startup_name)
    if contact.contact_type != "founder":
        if re.search(r"\bteam\b", first_line, re.I):
            return text
        rest = text.splitlines()[1:]
        return "\n".join([f"Hi {names},", *rest]).strip()
    first_names = [
        str(name).split()[0].lower()
        for name in (contact.founder_names or [contact.name])
        if str(name).strip()
    ]
    lower_line = first_line.lower()
    if len(first_line) <= 100 and any(name in lower_line for name in first_names):
        rest = text.splitlines()[1:]
        return "\n".join([f"Hi {names},", *rest]).strip()
    return f"Hi {names},\n\n{text}"


async def _quality_ai(
    db: Session, draft: FounderEmailDraft, context: dict
) -> tuple[FounderEmailQuality | None, str]:
    router = AIRouter(db)
    if not router.available("founder_email_quality"):
        return None, "No AI quality evaluator is configured."
    try:
        result, _provider = await router.generate_structured(
            "founder_email_quality",
            _quality_messages(draft, context),
            FounderEmailQuality,
            temperature=0.1,
        )
        return result, ""
    except ProviderError as exc:
        return None, f"AI quality evaluation failed: {exc.message}"


async def _assess(
    db: Session,
    *,
    draft: FounderEmailDraft,
    context: dict,
    threshold: int,
    exclude_email_id: int | None = None,
) -> dict:
    other_bodies = _other_bodies(
        db, context["campaign"].id, exclude_id=exclude_email_id
    )
    evidence_ids = [
        value
        for value in draft.evidence_ids
        if value in {item.get("id") for item in (context["opportunity"].evidence or [])}
    ]
    deterministic = deterministic_evaluate(
        subject=draft.subject,
        body=draft.body,
        contact=context["contact"],
        research=context["research"],
        opportunity=context["opportunity"],
        profile=context["profile"],
        evidence_ids=evidence_ids,
        other_bodies=other_bodies,
    )
    ai, ai_error = await _quality_ai(db, draft, context)
    combined = combine_quality(
        ai, deterministic, threshold=threshold, ai_error=ai_error
    )
    combined["ai"] = ai.model_dump() if ai else None
    combined["evidence_ids"] = evidence_ids
    return combined


def _email_values(
    *,
    context: dict,
    draft: FounderEmailDraft,
    quality: dict,
    attempts: int,
    history: list[dict],
    status: str,
    provider_name: str | None,
    model: str | None,
    error: str = "",
) -> dict:
    selected = _selected_evidence(context["opportunity"], quality.get("evidence_ids", []))
    contact = context["contact"]
    return {
        "campaign_id": context["campaign"].id,
        "startup_id": context["startup"].id,
        "contact_id": contact.id,
        "research_id": context["research"].id,
        "opportunity_id": context["opportunity"].id,
        "recipient_name": context["greeting_target"],
        "recipient_email": contact.email,
        "subject": textutils.normalize_ws(draft.subject)[:300],
        "body": draft.body.strip()[:12000],
        "word_count": word_count(draft.body),
        "personalization_score": quality.get("overall"),
        "personalization_rationale": textutils.normalize_ws(
            draft.personalization_rationale
        )[:4000],
        "evidence": selected,
        "quality": quality,
        "quality_scores": quality.get("dimensions", {}),
        "review_flags": quality.get("review_flags", []),
        "similarity_warning": "Campaign similarity" in (quality.get("review_flags") or [])
        and "Email body or opening is too similar to another campaign email."
        or "",
        "status": status,
        "provider_name": provider_name,
        "model": model,
        "prompt_version": PROMPT_VERSIONS["founder_email"],
        "issues": quality.get("issues", []),
        "generation_attempts": attempts,
        "regeneration_history": history,
        "manual_overrides": [],
        "eligibility_snapshot": {
            "contact_type": contact.contact_type,
            "founder_names": contact.founder_names,
            "review_required": contact.review_required,
            "campaign_id": context["campaign"].id,
            "opportunity_id": context["opportunity"].id,
            "opportunity_status": context["opportunity"].status,
            "research_id": context["research"].id,
            "research_review_status": context["research"].review_status,
        },
        "review_notes": "",
        "approved_at": None,
        "reviewed_at": None,
        "error": error,
        "generated_at": utcnow(),
    }


def _set_generation_failure(
    db: Session,
    context: dict,
    *,
    message: str,
    existing: OutreachEmail | None,
    history: list[dict],
) -> OutreachEmail:
    email = existing or OutreachEmail(
        campaign_id=context["campaign"].id,
        startup_id=context["startup"].id,
        contact_id=context["contact"].id,
        research_id=context["research"].id,
        opportunity_id=context["opportunity"].id,
        recipient_email=context["contact"].email,
        recipient_name=context["greeting_target"],
    )
    if existing is None:
        db.add(email)
    email.status = "failed"
    email.error = message[:3000]
    email.issues = [message[:500]]
    email.generation_attempts = len(history)
    email.regeneration_history = history
    email.generated_at = utcnow()
    db.commit()
    db.refresh(email)
    return email


async def generate_email(
    db: Session,
    contact_id: int,
    *,
    force: bool = False,
) -> dict:
    context = _context(db, contact_id)
    contact = context["contact"]
    existing = db.scalar(
        select(OutreachEmail).where(
            OutreachEmail.campaign_id == contact.campaign_id,
            OutreachEmail.contact_id == contact.id,
        )
    )
    if existing is not None and not force:
        raise ValidationFailure(
            "An email already exists for this contact in this campaign. "
            "Use regenerate explicitly."
        )
    if existing is not None and existing.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be regenerated.")
    threshold = int(context["campaign"].min_personalization_score or 80)
    router = AIRouter(db)
    if not router.available("founder_email"):
        email = _set_generation_failure(
            db,
            context,
            message="No AI provider is configured for founder email generation.",
            existing=existing,
            history=[],
        )
        return {"status": "failed", "error": email.error, "email": email}
    history: list[dict] = []
    last_draft: FounderEmailDraft | None = None
    last_quality: dict | None = None
    provider_name = None
    model = None
    retry_instruction = ""
    error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            draft, provider = await router.generate_structured(
                "founder_email",
                _generation_messages(context, retry_instruction=retry_instruction),
                FounderEmailDraft,
                temperature=0.45,
            )
        except ProviderError as exc:
            error = f"AI email generation failed: {exc.message}"
            history.append(
                {
                    "attempt": attempt,
                    "status": "provider_error",
                    "error": error,
                    "at": iso(utcnow()),
                }
            )
            retry_instruction = (
                "The previous provider call failed. Produce a fresh, shorter draft."
            )
            continue
        provider_name = provider.name
        model = provider.model
        draft.subject = textutils.normalize_ws(draft.subject)[:300]
        draft.body = _ensure_greeting((draft.body or "").strip()[:12000], context["contact"], context["startup"].name)
        draft.evidence_ids = list(
            dict.fromkeys(
                value
                for value in draft.evidence_ids
                if value
                in {
                    item.get("id")
                    for item in (context["opportunity"].evidence or [])
                }
            )
        )
        if not draft.subject or not draft.body:
            error = "AI returned an empty subject or body."
            history.append(
                {
                    "attempt": attempt,
                    "status": "invalid_output",
                    "error": error,
                    "at": iso(utcnow()),
                }
            )
            retry_instruction = "Return a complete subject and 100-160 word email body."
            continue
        quality = await _assess(
            db,
            draft=draft,
            context=context,
            threshold=threshold,
            exclude_email_id=existing.id if existing else None,
        )
        last_draft = draft
        last_quality = quality
        history.append(
            {
                "attempt": attempt,
                "status": "draft",
                "subject": draft.subject,
                "body": draft.body,
                "word_count": word_count(draft.body),
                "quality": quality,
                "at": iso(utcnow()),
                "provider": provider_name,
                "model": model,
            }
        )
        if quality.get("approval_allowed"):
            error = ""
            break
        error = "; ".join(quality.get("issues", [])[:6]) or "Below quality threshold."
        retry_instruction = (
            "The previous draft failed quality checks. "
            + error
            + " Use a different opening and paragraph structure. "
            "Do not merely substitute synonyms. Keep one specific opportunity and one CTA."
        )
    if last_draft is None or last_quality is None:
        email = _set_generation_failure(
            db,
            context,
            message=error or "Email generation failed.",
            existing=existing,
            history=history,
        )
        return {"status": "failed", "error": email.error, "email": email}
    allowed = bool(last_quality.get("approval_allowed"))
    status = "draft" if allowed else "needs_review"
    values = _email_values(
        context=context,
        draft=last_draft,
        quality=last_quality,
        attempts=len(history),
        history=history,
        status=status,
        provider_name=provider_name,
        model=model,
        error=error if not allowed else "",
    )
    if existing is None:
        email = OutreachEmail(**values)
        db.add(email)
    else:
        email = existing
        for key, value in values.items():
            setattr(email, key, value)
    db.commit()
    db.refresh(email)
    log_activity(
        db,
        "founder_email_generated",
        f"Generated founder email for {context['contact'].email} at {context['startup'].name}: "
        f"status={email.status}, score={email.personalization_score}.",
        meta={
            "email_id": email.id,
            "startup_id": context["startup"].id,
            "contact_id": context["contact"].id,
            "status": email.status,
            "score": email.personalization_score,
        },
    )
    return {"status": email.status, "error": email.error, "email": email}




def _campaign_generation_contacts(
    db: Session, campaign_id: int, *, force: bool
) -> list[FounderContact]:
    campaign = db.get(OutreachCampaign, campaign_id)
    if campaign is None:
        return []
    existing = {
        email.contact_id: email
        for email in db.scalars(
            select(OutreachEmail).where(
                OutreachEmail.campaign_id == campaign_id,
                OutreachEmail.followup_index == 0,
            )
        ).all()
    }
    ready: list[FounderContact] = []
    for contact in db.scalars(
        select(FounderContact)
        .where(FounderContact.campaign_id == campaign_id)
        .order_by(FounderContact.id)
    ).all():
        previous = existing.get(contact.id)
        if previous is not None and not force:
            continue
        if previous is not None and previous.sent_at is not None:
            continue
        if _contact_eligibility(db, contact):
            continue
        research = latest_approved_research(db, contact.startup_id)
        if research is None or research.status not in {"completed", "partial"}:
            continue
        if research.review_status != "approved":
            continue
        opportunity = _approved_primary_opportunity(db, contact.startup_id)
        if opportunity is None or not opportunity.evidence:
            continue
        ready.append(contact)
    return ready


async def generate_emails_batch(
    db: Session,
    *,
    campaign_id: int | None = None,
    startup_ids: list[int] | None = None,
    contact_ids: list[int] | None = None,
    force: bool = False,
) -> dict:
    contacts: list[FounderContact] = []
    if contact_ids:
        contacts = [
            row for row in (db.get(FounderContact, contact_id) for contact_id in contact_ids)
            if row is not None
        ]
    elif startup_ids:
        contacts = list(
            db.scalars(
                select(FounderContact)
                .where(FounderContact.startup_id.in_(startup_ids))
                .order_by(FounderContact.id)
            ).all()
        )
    elif campaign_id is not None:
        contacts = _campaign_generation_contacts(db, campaign_id, force=force)
        if not contacts:
            raise ValidationFailure(
                "No new eligible contacts with approved research and a primary opportunity. "
                "Run Prepare campaign, then approve any pending research/opportunities first."
            )
    if not contacts:
        raise ValidationFailure("No contacts matched the generation selection.")
    results = []
    for contact in contacts:
        try:
            result = await generate_email(db, contact.id, force=force)
            results.append(
                {
                    "contact_id": contact.id,
                    "startup_id": contact.startup_id,
                    "email": contact.email,
                    "ok": result["status"] != "failed",
                    "status": result["status"],
                    "error": result["error"],
                    "email_id": result["email"].id,
                }
            )
        except Exception as exc:  # noqa: BLE001 - isolate one contact
            results.append(
                {
                    "contact_id": contact.id,
                    "startup_id": contact.startup_id,
                    "email": contact.email,
                    "ok": False,
                    "status": "ineligible",
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
            )
    return {
        "attempted": len(contacts),
        "generated": sum(1 for item in results if item["ok"]),
        "failed": sum(1 for item in results if not item["ok"]),
        "results": results,
    }


def _email_context_for_edit(db: Session, email: OutreachEmail) -> dict:
    context = _context(db, email.contact_id)
    context["opportunity"] = (
        db.get(OpportunityMatch, email.opportunity_id)
        if email.opportunity_id
        else context["opportunity"]
    )
    context["research"] = (
        db.get(StartupResearch, email.research_id)
        if email.research_id
        else context["research"]
    )
    context["email_quality_ai"] = (email.quality or {}).get("ai")
    return context


def update_email(db: Session, email: OutreachEmail, payload: FounderEmailUpdate) -> OutreachEmail:
    if email.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be edited.")
    context = _email_context_for_edit(db, email)
    values = payload.model_dump(exclude_unset=True)
    manual = set(email.manual_overrides or [])
    if "subject" in values:
        email.subject = textutils.normalize_ws(values["subject"] or "")[:300]
        manual.add("subject")
    if "body" in values:
        email.body = (values["body"] or "").strip()[:12000]
        manual.add("body")
    if "review_notes" in values:
        email.review_notes = textutils.normalize_ws(values["review_notes"] or "")[:3000]
    email.word_count = word_count(email.body)
    draft = FounderEmailDraft(
        subject=email.subject,
        body=email.body,
        personalization_rationale=email.personalization_rationale,
        evidence_ids=[item.get("id") for item in (email.evidence or []) if item.get("id")],
    )
    threshold = int(context["campaign"].min_personalization_score or 80)
    quality = awaitable_assess(db, draft, context, threshold, email.id)
    email.quality = quality
    email.quality_scores = quality.get("dimensions", {})
    email.personalization_score = quality.get("overall")
    email.review_flags = quality.get("review_flags", [])
    email.issues = quality.get("issues", [])
    email.status = "draft" if quality.get("approval_allowed") else "needs_review"
    email.approved_at = None
    email.reviewed_at = None
    email.manual_overrides = sorted(manual)
    email.error = "" if quality.get("approval_allowed") else "; ".join(
        quality.get("issues", [])[:5]
    )
    db.commit()
    db.refresh(email)
    log_activity(
        db,
        "founder_email_edited",
        f"Edited founder email for {email.recipient_email}.",
        meta={"email_id": email.id, "status": email.status},
    )
    return email


def awaitable_assess(
    db: Session,
    draft: FounderEmailDraft,
    context: dict,
    threshold: int,
    email_id: int,
) -> dict:
    # Edit-time assessment is deterministic plus the stored AI evaluation. Approval
    # re-runs the same checks, so a changed email cannot keep an accidental pass.
    other_bodies = _other_bodies(db, context["campaign"].id, exclude_id=email_id)
    evidence_ids = [
        value
        for value in draft.evidence_ids
        if value in {item.get("id") for item in (context["opportunity"].evidence or [])}
    ]
    deterministic = deterministic_evaluate(
        subject=draft.subject,
        body=draft.body,
        contact=context["contact"],
        research=context["research"],
        opportunity=context["opportunity"],
        profile=context["profile"],
        evidence_ids=evidence_ids,
        other_bodies=other_bodies,
    )
    existing_ai = None
    # Reuse only the AI dimensions from the original generation, not stale hard failures.
    stored = context.get("email_quality_ai")
    if isinstance(stored, dict):
        try:
            existing_ai = FounderEmailQuality(**stored)
        except Exception:  # noqa: BLE001
            existing_ai = None
    combined = combine_quality(
        existing_ai,
        deterministic,
        threshold=threshold,
        ai_error="" if existing_ai else "AI quality evaluation is unavailable after manual edit.",
    )
    combined["ai"] = existing_ai.model_dump() if existing_ai else None
    return combined


def approve_email(db: Session, email: OutreachEmail, notes: str = "") -> OutreachEmail:
    if email.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be approved again.")
    context = _email_context_for_edit(db, email)
    issues = _contact_eligibility(db, context["contact"])
    if issues:
        raise ValidationFailure("; ".join(issues))
    threshold = int(context["campaign"].min_personalization_score or 80)
    quality = email.quality or {}
    ai = quality.get("ai")
    ai_obj = None
    if isinstance(ai, dict):
        try:
            ai_obj = FounderEmailQuality(**ai)
        except Exception:  # noqa: BLE001
            ai_obj = None
    draft = FounderEmailDraft(
        subject=email.subject,
        body=email.body,
        personalization_rationale=email.personalization_rationale,
        evidence_ids=[item.get("id") for item in (email.evidence or []) if item.get("id")],
    )
    deterministic = deterministic_evaluate(
        subject=draft.subject,
        body=draft.body,
        contact=context["contact"],
        research=context["research"],
        opportunity=context["opportunity"],
        profile=context["profile"],
        evidence_ids=draft.evidence_ids,
        other_bodies=_other_bodies(db, context["campaign"].id, exclude_id=email.id),
    )
    combined = combine_quality(
        ai_obj,
        deterministic,
        threshold=threshold,
        ai_error=quality.get("ai_error", ""),
    )
    email.quality = combined
    email.quality_scores = combined.get("dimensions", {})
    email.personalization_score = combined.get("overall")
    email.review_flags = combined.get("review_flags", [])
    email.issues = combined.get("issues", [])
    if not combined.get("approval_allowed"):
        db.commit()
        raise ValidationFailure(
            "Email cannot be approved: "
            + "; ".join((combined.get("issues") or ["quality threshold not met"])[:6])
        )
    email.status = "approved"
    email.approved_at = utcnow()
    email.reviewed_at = utcnow()
    email.review_notes = textutils.normalize_ws(notes)[:3000]
    email.error = ""
    db.commit()
    db.refresh(email)
    log_activity(
        db,
        "founder_email_approved",
        f"Approved founder email for {email.recipient_email}.",
        meta={"email_id": email.id, "score": email.personalization_score},
    )
    return email


def reject_email(db: Session, email: OutreachEmail, reason: str = "") -> OutreachEmail:
    if email.sent_at is not None:
        raise UnsafeOperation("Sent emails cannot be rejected.")
    email.status = "rejected"
    email.approved_at = None
    email.reviewed_at = utcnow()
    email.review_notes = textutils.normalize_ws(reason)[:3000]
    db.commit()
    db.refresh(email)
    log_activity(
        db,
        "founder_email_rejected",
        f"Rejected founder email for {email.recipient_email}.",
        meta={"email_id": email.id},
    )
    return email


def bulk_approve(
    db: Session,
    email_ids: list[int],
    *,
    confirm: bool,
    typed_confirmation: str,
) -> dict:
    if not confirm or typed_confirmation.strip().upper() != "APPROVE":
        raise UnsafeOperation(
            "Bulk approval requires the confirmation checkbox and typing APPROVE."
        )
    approved = []
    failed = []
    for email_id in email_ids:
        email = db.get(OutreachEmail, email_id)
        if email is None:
            failed.append({"email_id": email_id, "error": "Not found"})
            continue
        try:
            approve_email(db, email)
            approved.append(email_id)
        except Exception as exc:  # noqa: BLE001
            failed.append(
                {"email_id": email_id, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            )
    return {"approved": approved, "failed": failed}


def serialize_email(db: Session, email: OutreachEmail) -> dict:
    contact = db.get(FounderContact, email.contact_id)
    startup = db.get(Startup, email.startup_id)
    opportunity = db.get(OpportunityMatch, email.opportunity_id) if email.opportunity_id else None
    research = db.get(StartupResearch, email.research_id) if email.research_id else None
    return {
        "id": email.id,
        "campaign_id": email.campaign_id,
        "startup_id": email.startup_id,
        "contact_id": email.contact_id,
        "research_id": email.research_id,
        "opportunity_id": email.opportunity_id,
        "startup_name": startup.name if startup else "",
        "contact_type": contact.contact_type if contact else "",
        "founder_names": contact.founder_names if contact else [],
        "recipient_name": email.recipient_name,
        "recipient_email": email.recipient_email,
        "subject": email.subject,
        "body": email.body,
        "word_count": email.word_count,
        "personalization_score": email.personalization_score,
        "personalization_rationale": email.personalization_rationale,
        "evidence": email.evidence or [],
        "quality": email.quality or {},
        "quality_scores": email.quality_scores or {},
        "review_flags": email.review_flags or [],
        "similarity_warning": email.similarity_warning,
        "status": email.status,
        "provider_name": email.provider_name,
        "model": email.model,
        "prompt_version": email.prompt_version,
        "issues": email.issues or [],
        "generation_attempts": email.generation_attempts,
        "regeneration_history": email.regeneration_history or [],
        "manual_overrides": email.manual_overrides or [],
        "eligibility_snapshot": email.eligibility_snapshot or {},
        "review_notes": email.review_notes,
        "approved_at": iso(email.approved_at),
        "reviewed_at": iso(email.reviewed_at),
        "scheduled_at": iso(email.scheduled_at),
        "sent_at": iso(email.sent_at),
        "message_id": email.message_id,
        "generated_at": iso(email.generated_at),
        "created_at": iso(email.created_at),
        "updated_at": iso(email.updated_at),
        "opportunity_title": opportunity.title if opportunity else "",
        "opportunity_status": opportunity.status if opportunity else "",
        "opportunity_evidence": opportunity.evidence if opportunity else [],
        "research_status": research.status if research else "",
        "research_review_status": research.review_status if research else "",
        "research_summary": {
            "description": research.description if research else "",
            "products": research.products if research else [],
            "value_proposition": research.value_proposition if research else "",
        },
    }
