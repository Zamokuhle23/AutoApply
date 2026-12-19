from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import OPPORTUNITY_MATCHING_SYSTEM, OPPORTUNITY_MATCHING_USER, PROMPT_VERSIONS
from app.ai.router import AIRouter
from app.core.errors import ProviderError, ValidationFailure
from app.core.security import wrap_untrusted
from app.core.timeutils import iso, utcnow
from app.db.models import OpportunityMatch, Startup, StartupResearch
from app.services import textutils
from app.services.activity import log_activity
from app.services.founder_outreach.opportunity_scoring import score_opportunity
from app.services.founder_outreach.opportunity_settings import (
    get_opportunity_profile,
    profile_for_prompt,
)
from app.services.founder_outreach.schemas import (
    OpportunityCandidate,
    OpportunityExtraction,
    OpportunityUpdate,
)

DUPLICATE_THRESHOLD = 0.82


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").lower()).strip()


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize_text(left), _normalize_text(right)).ratio()


def latest_approved_research(db: Session, startup_id: int) -> StartupResearch | None:
    return db.scalar(
        select(StartupResearch)
        .where(StartupResearch.startup_id == startup_id)
        .order_by(StartupResearch.id.desc())
    )


def _research_payload(research: StartupResearch) -> dict:
    findings = research.findings or {}
    return {
        "description": research.description or findings.get("description", ""),
        "products": research.products or [],
        "customers": research.customers,
        "industries": findings.get("industries", []),
        "business_model": research.business_model,
        "value_proposition": research.value_proposition,
        "technology_and_ai": research.technologies or [],
        "company_stage": research.growth_stage,
        "funding_context": research.funding_context,
        "growth_signals": research.growth_signals or [],
        "challenges": research.challenges or [],
        "hiring_signals": research.hiring_signals or [],
        "verified_facts": findings.get("verified_facts", []),
        "inferences": findings.get("inferences", []),
        "unknowns": findings.get("unknowns", []),
    }


def _evidence_payload(research: StartupResearch) -> list[dict]:
    return [
        {
            "id": item.get("id"),
            "url": item.get("url"),
            "page_title": item.get("page_title"),
            "quote": item.get("quote"),
            "confidence": item.get("confidence"),
        }
        for item in (research.evidence or [])
    ]


def _campaign_duplicate_warning(
    db: Session,
    startup: Startup,
    candidate: OpportunityCandidate,
    *,
    current_startup_id: int | None = None,
) -> str:
    text = f"{candidate.title} {candidate.proposed_contribution}"
    rows = db.scalars(
        select(OpportunityMatch)
        .join(Startup, Startup.id == OpportunityMatch.startup_id)
        .where(
            Startup.campaign_id == startup.campaign_id,
            OpportunityMatch.startup_id != (current_startup_id or startup.id),
            OpportunityMatch.status != "rejected",
        )
    ).all()
    for row in rows:
        score = similarity(text, f"{row.title} {row.proposed_contribution}")
        if score >= DUPLICATE_THRESHOLD:
            return (
                f"Similar to opportunity '{row.title}' at "
                f"startup #{row.startup_id} ({round(score * 100)}% text similarity)."
            )
    return ""


def _deduplicate_candidates(scored: list[tuple[dict, OpportunityCandidate]]) -> list[tuple[dict, OpportunityCandidate]]:
    kept: list[tuple[dict, OpportunityCandidate]] = []
    for score, candidate in scored:
        text = f"{candidate.title} {candidate.proposed_contribution}"
        if any(
            similarity(text, f"{other.title} {other.proposed_contribution}") >= 0.78
            for _, other in kept
        ):
            continue
        kept.append((score, candidate))
    return kept


def _validate_relevant_skills(candidate: OpportunityCandidate, profile: dict) -> list[str]:
    profile_text = " ".join(profile.get("capabilities") or []).lower()
    values = []
    for skill in candidate.relevant_skills:
        value = textutils.normalize_ws(skill)[:200]
        if not value:
            continue
        tokens = [
            token
            for token in re.findall(r"[a-z][a-z0-9+#.\-]{2,}", value.lower())
            if token not in {"and", "the", "with", "for", "systems", "development"}
        ]
        if not tokens or any(token in profile_text for token in tokens):
            values.append(value)
    return list(dict.fromkeys(values))[:10]


def _build_messages(startup: Startup, research: StartupResearch, profile: dict) -> list[dict]:
    research_text = wrap_untrusted(
        "approved_research",
        json.dumps(_research_payload(research), ensure_ascii=False),
        max_chars=30000,
    )
    evidence_text = wrap_untrusted(
        "research_evidence",
        json.dumps(_evidence_payload(research), ensure_ascii=False),
        max_chars=30000,
    )
    return [
        {"role": "system", "content": OPPORTUNITY_MATCHING_SYSTEM},
        {
            "role": "user",
            "content": OPPORTUNITY_MATCHING_USER.format(
                profile=profile_for_prompt(profile),
                company=startup.name,
                research=research_text,
                evidence=evidence_text,
                schema=json.dumps(OpportunityExtraction.model_json_schema()),
            ),
        },
    ]


def _set_failed(db: Session, startup: Startup, message: str) -> dict:
    startup.opportunity_status = "failed"
    startup.opportunity_error = message[:3000]
    startup.opportunities_generated_at = utcnow()
    db.commit()
    db.refresh(startup)
    return {
        "status": "failed",
        "error": message,
        "startup": startup,
        "research": None,
        "opportunities": [],
        "unchanged": False,
    }


def _select_primary(opportunities: list[OpportunityMatch]) -> None:
    active = [row for row in opportunities if row.status != "rejected"]
    if not active:
        return
    active.sort(key=lambda row: (-row.overall_score, row.id or 0))
    if active[0].status in {"draft", "approved"} and active[0].overall_score >= 55:
        active[0].is_primary = True
        for row in active[1:]:
            row.is_primary = False


async def generate_opportunities(
    db: Session,
    startup: Startup,
    *,
    force: bool = False,
) -> dict:
    research = latest_approved_research(db, startup.id)
    if research is None:
        raise ValidationFailure("Run startup research before opportunity matching.")
    if research.review_status != "approved":
        raise ValidationFailure(
            "Approve the research profile before generating opportunities."
        )
    if research.status not in {"completed", "partial"}:
        raise ValidationFailure("Research is not complete enough to generate opportunities.")
    existing = list(
        db.scalars(
            select(OpportunityMatch)
            .where(OpportunityMatch.startup_id == startup.id)
            .order_by(OpportunityMatch.rank)
        ).all()
    )
    if (
        existing
        and not force
        and startup.opportunity_status in {"completed", "needs_review"}
        and all(row.research_id == research.id for row in existing)
    ):
        return {
            "status": startup.opportunity_status,
            "error": startup.opportunity_error,
            "startup": startup,
            "research": research,
            "opportunities": existing,
            "unchanged": True,
        }
    if (
        not existing
        and not force
        and startup.opportunity_status == "no_strong_match"
    ):
        return {
            "status": "no_strong_match",
            "error": startup.opportunity_error,
            "startup": startup,
            "research": research,
            "opportunities": [],
            "unchanged": True,
        }

    startup.opportunity_status = "running"
    startup.opportunity_error = ""
    db.commit()
    profile = get_opportunity_profile(db)
    router = AIRouter(db)
    if not router.available("founder_opportunity"):
        return _set_failed(
            db,
            startup,
            "No AI provider is configured for founder opportunity matching.",
        )
    try:
        extraction, provider = await router.generate_structured(
            "founder_opportunity",
            _build_messages(startup, research, profile),
            OpportunityExtraction,
            temperature=0.2,
        )
    except ProviderError as exc:
        return _set_failed(
            db,
            startup,
            f"AI provider failed during opportunity matching: {exc.message}",
        )

    scored: list[tuple[dict, OpportunityCandidate]] = []
    for candidate in extraction.opportunities[:5]:
        if not candidate.title.strip() or not candidate.proposed_contribution.strip():
            continue
        score = score_opportunity(candidate, research, profile)
        scored.append((score, candidate))
    scored.sort(key=lambda pair: pair[0]["overall_score"], reverse=True)
    scored = _deduplicate_candidates(scored)[:3]

    for row in existing:
        db.delete(row)
    db.flush()
    opportunities: list[OpportunityMatch] = []
    for rank, (score, candidate) in enumerate(scored, start=1):
        evidence = score["evidence"]
        duplicate_warning = _campaign_duplicate_warning(
            db, startup, candidate, current_startup_id=startup.id
        )
        status = "needs_review" if score["needs_review"] or duplicate_warning else "draft"
        related_skills = _validate_relevant_skills(candidate, profile)
        opportunity = OpportunityMatch(
            startup_id=startup.id,
            research_id=research.id,
            opportunity_type=candidate.business_area[:120],
            business_area=candidate.business_area[:120],
            title=candidate.title[:300],
            business_problem=candidate.observed_context[:5000],
            proposed_contribution=candidate.proposed_contribution[:5000],
            expected_outcome=candidate.expected_outcome[:3000],
            why_skills_relevant=candidate.why_skills_relevant[:3000],
            introduction_angle=candidate.introduction_angle[:3000],
            relevant_skills=related_skills,
            evidence=evidence,
            assumptions=[textutils.normalize_ws(item)[:500] for item in candidate.assumptions if item],
            unknowns=[textutils.normalize_ws(item)[:500] for item in candidate.unknowns if item],
            scores={
                "business_relevance": score["business_relevance"],
                "evidence_strength": score["evidence_strength"],
                "technical_feasibility": score["technical_feasibility"],
                "capability_alignment": score["capability_alignment"],
                "potential_impact": score["potential_impact"],
                "specificity": score["specificity"],
                "overall": score["overall_score"],
                "weights": score["weights"],
                "review_reasons": score["review_reasons"],
            },
            business_relevance=score["business_relevance"],
            evidence_strength=score["evidence_strength"],
            technical_feasibility=score["technical_feasibility"],
            capability_alignment=score["capability_alignment"],
            potential_impact=score["potential_impact"],
            specificity=score["specificity"],
            overall_score=score["overall_score"],
            evidence_confidence=score["evidence_confidence"],
            confidence=score["evidence_confidence"],
            rank=rank,
            is_primary=False,
            status=status,
            duplicate_warning=duplicate_warning,
            # The observed context is the closest existing field for the business problem.
            rationale=candidate.opportunity[:3000],
            provider_name=provider.name,
            model=provider.model,
            prompt_version=PROMPT_VERSIONS["founder_opportunity"],
        )
        db.add(opportunity)
        db.flush()
        opportunities.append(opportunity)

    opportunities.sort(key=lambda row: (-row.overall_score, row.id or 0))
    for rank, row in enumerate(opportunities, start=1):
        row.rank = rank
    _select_primary(opportunities)
    if opportunities:
        startup.opportunity_status = (
            "completed" if any(row.is_primary for row in opportunities) else "needs_review"
        )
    else:
        startup.opportunity_status = "no_strong_match"
    startup.opportunity_error = extraction.notes[:3000] if not opportunities else ""
    startup.opportunities_generated_at = utcnow()
    db.commit()
    for row in opportunities:
        db.refresh(row)
    db.refresh(startup)
    log_activity(
        db,
        "founder_opportunities_generated",
        f"Generated {len(opportunities)} opportunity match(es) for {startup.name}.",
        meta={
            "startup_id": startup.id,
            "research_id": research.id,
            "status": startup.opportunity_status,
            "scores": [row.overall_score for row in opportunities],
        },
    )
    return {
        "status": startup.opportunity_status,
        "error": startup.opportunity_error,
        "startup": startup,
        "research": research,
        "opportunities": opportunities,
        "unchanged": False,
    }


def update_opportunity(
    db: Session, opportunity: OpportunityMatch, payload: OpportunityUpdate
) -> OpportunityMatch:
    values = payload.model_dump(exclude_unset=True)
    field_map = {
        "title": ("title", 300),
        "business_area": ("business_area", 120),
        "observed_context": ("business_problem", 5000),
        "opportunity": ("rationale", 3000),
        "proposed_contribution": ("proposed_contribution", 5000),
        "expected_outcome": ("expected_outcome", 3000),
        "why_skills_relevant": ("why_skills_relevant", 3000),
        "introduction_angle": ("introduction_angle", 3000),
        "review_notes": ("review_notes", 3000),
    }
    manual = set(opportunity.manual_overrides or [])
    for key, (field, limit) in field_map.items():
        if key in values:
            setattr(
                opportunity,
                field,
                textutils.normalize_ws(values[key] or "")[:limit],
            )
            manual.add(key)
    if "relevant_skills" in values:
        opportunity.relevant_skills = [
            textutils.normalize_ws(item)[:200]
            for item in values["relevant_skills"] or []
            if item
        ]
        manual.add("relevant_skills")
    if "assumptions" in values:
        opportunity.assumptions = [
            textutils.normalize_ws(item)[:500]
            for item in values["assumptions"] or []
            if item
        ]
        manual.add("assumptions")
    if "unknowns" in values:
        opportunity.unknowns = [
            textutils.normalize_ws(item)[:500]
            for item in values["unknowns"] or []
            if item
        ]
        manual.add("unknowns")
    opportunity.manual_overrides = sorted(manual)
    opportunity.status = "draft"
    opportunity.reviewed_at = None
    opportunity.is_primary = False
    db.commit()
    db.refresh(opportunity)
    siblings = list(
        db.scalars(
            select(OpportunityMatch).where(
                OpportunityMatch.startup_id == opportunity.startup_id
            )
        ).all()
    )
    _select_primary(siblings)
    db.commit()
    log_activity(
        db,
        "founder_opportunity_edited",
        f"Edited opportunity '{opportunity.title}' for startup #{opportunity.startup_id}.",
        meta={"opportunity_id": opportunity.id, "fields": sorted(manual)},
    )
    return opportunity


def approve_opportunity(
    db: Session, opportunity: OpportunityMatch, notes: str = ""
) -> OpportunityMatch:
    if opportunity.status == "rejected":
        raise ValidationFailure("Rejected opportunities cannot be approved.")
    opportunity.status = "approved"
    opportunity.reviewed_at = utcnow()
    opportunity.review_notes = textutils.normalize_ws(notes)[:3000]
    siblings = list(
        db.scalars(
            select(OpportunityMatch).where(
                OpportunityMatch.startup_id == opportunity.startup_id
            )
        ).all()
    )
    for row in siblings:
        row.is_primary = row.id == opportunity.id
    startup = db.get(Startup, opportunity.startup_id)
    if startup is not None:
        startup.opportunity_status = "completed"
        startup.opportunity_error = ""
    db.commit()
    db.refresh(opportunity)
    log_activity(
        db,
        "founder_opportunity_approved",
        f"Approved opportunity '{opportunity.title}' for startup #{opportunity.startup_id}.",
        meta={"opportunity_id": opportunity.id},
    )
    return opportunity


def reject_opportunity(
    db: Session, opportunity: OpportunityMatch, reason: str = ""
) -> OpportunityMatch:
    opportunity.status = "rejected"
    opportunity.is_primary = False
    opportunity.reviewed_at = utcnow()
    opportunity.review_notes = textutils.normalize_ws(reason)[:3000]
    siblings = list(
        db.scalars(
            select(OpportunityMatch).where(
                OpportunityMatch.startup_id == opportunity.startup_id
            )
        ).all()
    )
    _select_primary([row for row in siblings if row.id != opportunity.id])
    active = [row for row in siblings if row.status != "rejected"]
    startup = db.get(Startup, opportunity.startup_id)
    if startup is not None:
        startup.opportunity_status = "needs_review" if active else "no_strong_match"
    db.commit()
    db.refresh(opportunity)
    log_activity(
        db,
        "founder_opportunity_rejected",
        f"Rejected opportunity '{opportunity.title}' for startup #{opportunity.startup_id}.",
        meta={"opportunity_id": opportunity.id},
    )
    return opportunity


def serialize_opportunity(opportunity: OpportunityMatch) -> dict:
    return {
        "id": opportunity.id,
        "startup_id": opportunity.startup_id,
        "research_id": opportunity.research_id,
        "opportunity_type": opportunity.opportunity_type,
        "business_area": opportunity.business_area,
        "title": opportunity.title,
        "observed_context": opportunity.business_problem,
        "opportunity": opportunity.rationale,
        "proposed_contribution": opportunity.proposed_contribution,
        "expected_outcome": opportunity.expected_outcome,
        "why_skills_relevant": opportunity.why_skills_relevant,
        "introduction_angle": opportunity.introduction_angle,
        "relevant_skills": opportunity.relevant_skills or [],
        "evidence": opportunity.evidence or [],
        "assumptions": opportunity.assumptions or [],
        "unknowns": opportunity.unknowns or [],
        "scores": opportunity.scores or {},
        "business_relevance": opportunity.business_relevance,
        "evidence_strength": opportunity.evidence_strength,
        "technical_feasibility": opportunity.technical_feasibility,
        "capability_alignment": opportunity.capability_alignment,
        "potential_impact": opportunity.potential_impact,
        "specificity": opportunity.specificity,
        "overall_score": opportunity.overall_score,
        "evidence_confidence": opportunity.evidence_confidence,
        "confidence": opportunity.confidence,
        "rank": opportunity.rank,
        "is_primary": opportunity.is_primary,
        "status": opportunity.status,
        "review_notes": opportunity.review_notes,
        "duplicate_warning": opportunity.duplicate_warning,
        "manual_overrides": opportunity.manual_overrides or [],
        "reviewed_at": iso(opportunity.reviewed_at),
        "provider_name": opportunity.provider_name,
        "model": opportunity.model,
        "prompt_version": opportunity.prompt_version,
        "created_at": iso(opportunity.created_at),
        "updated_at": iso(opportunity.updated_at),
    }
