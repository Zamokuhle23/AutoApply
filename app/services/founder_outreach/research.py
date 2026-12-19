from __future__ import annotations

import json
import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import (
    FOUNDER_RESEARCH_SYSTEM,
    FOUNDER_RESEARCH_USER,
    PROMPT_VERSIONS,
)
from app.ai.router import AIRouter
from app.core.errors import ProviderError
from app.core.logging import get_logger
from app.core.security import scan_injection, wrap_untrusted
from app.core.timeutils import iso, utcnow
from app.db.models import Startup, StartupResearch
from app.services import textutils
from app.services.activity import log_activity
from app.services.founder_outreach.schemas import (
    Fact,
    ResearchExtraction,
    ResearchUpdate,
)
from app.services.founder_outreach.website_discovery import discover_pages

log = get_logger(__name__)

VALID_STATUSES = {"verified", "inferred", "unknown"}
MAX_EVIDENCE_QUOTE = 800


def _clamp(value: float | int | None, low: float = 0.0, high: float = 1.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip().lower()


def _fact_payload(fact: Fact | dict, evidence_map: dict[str, dict]) -> dict:
    if isinstance(fact, Fact):
        value = fact.value
        status = fact.status
        evidence_ids = fact.evidence_ids
        confidence = fact.confidence
        notes = fact.notes
    else:
        value = str(fact.get("value") or "")
        status = str(fact.get("status") or "unknown")
        evidence_ids = list(fact.get("evidence_ids") or [])
        confidence = fact.get("confidence") or 0
        notes = str(fact.get("notes") or "")
    value = textutils.normalize_ws(value)[:5000]
    status = (status or "unknown").lower()
    if status not in VALID_STATUSES:
        status = "inferred"
    valid_ids = [
        evidence_id
        for evidence_id in evidence_ids
        if evidence_id in evidence_map
    ]
    if status == "verified" and not valid_ids:
        status = "inferred" if value else "unknown"
        notes = (
            notes + " Evidence could not be verified against the supplied pages."
        ).strip()
    if status == "unknown":
        value = ""
    if status == "verified":
        confidence = _clamp(confidence or 0.8, 0.5, 0.99)
    elif status == "inferred":
        confidence = _clamp(confidence or 0.4, 0.1, 0.69)
    else:
        confidence = 0.0
    return {
        "value": value,
        "status": status,
        "evidence_ids": valid_ids,
        "confidence": round(confidence, 3),
        "notes": textutils.normalize_ws(notes)[:2000],
    }


def _collect_fact_list(
    facts: list[Fact],
    evidence_map: dict[str, dict],
) -> list[dict]:
    return [_fact_payload(fact, evidence_map) for fact in facts if fact]


def _result_payload(
    extraction: ResearchExtraction,
    pages: list[dict],
    *,
    provider_name: str | None = None,
    model: str | None = None,
    page_errors: list[str] | None = None,
    fallback_note: str = "",
) -> dict:
    page_map = {page["page_id"]: page for page in pages}
    valid_evidence: dict[str, dict] = {}
    rejected: list[dict] = []
    used_ids: set[str] = set()
    for index, item in enumerate(extraction.evidence, start=1):
        page_id = (item.page_id or "").strip().upper()
        quote = textutils.normalize_ws(item.quote)[:MAX_EVIDENCE_QUOTE]
        requested_id = (item.id or "").strip() or f"E{index}"
        canonical_id = requested_id
        suffix = 2
        while canonical_id in used_ids:
            canonical_id = f"{requested_id}-{suffix}"
            suffix += 1
        used_ids.add(canonical_id)
        page = page_map.get(page_id)
        if page is None:
            rejected.append(
                {
                    "id": canonical_id,
                    "page_id": page_id,
                    "quote": quote,
                    "reason": "Unknown page id.",
                }
            )
            continue
        searchable = _normalize(
            "\n".join(
                [
                    page.get("title", ""),
                    page.get("meta_description", ""),
                    page.get("text", ""),
                ]
            )
        )
        if len(quote) < 8 or _normalize(quote) not in searchable:
            rejected.append(
                {
                    "id": canonical_id,
                    "page_id": page_id,
                    "quote": quote,
                    "reason": "Quote was not found verbatim on the supplied page.",
                }
            )
            continue
        valid_evidence[canonical_id] = {
            "id": canonical_id,
            "url": page["url"],
            "page_title": page.get("title", ""),
            "quote": quote,
            "claim": textutils.normalize_ws(item.claim)[:1000],
            "retrieved_at": page.get("retrieved_at", ""),
            "content_hash": page.get("content_hash", ""),
            "confidence": round(_clamp(item.confidence or 0.8, 0.3, 0.99), 3),
            "verified": True,
        }
    # Model evidence ids are remapped through the canonical id where possible.
    remap = {
        (item.id or "").strip() or f"E{index}": canonical
        for index, item in enumerate(extraction.evidence, start=1)
        for canonical in [
            next(
                (
                    evidence_id
                    for evidence_id in valid_evidence
                    if evidence_id == ((item.id or "").strip() or f"E{index}")
                    or evidence_id.startswith(((item.id or "").strip() or f"E{index}") + "-")
                ),
                None,
            )
        ]
        if canonical
    }

    def remap_ids(ids: list[str]) -> list[str]:
        return [remap.get(value, value) for value in ids]

    description = _fact_payload(
        Fact(
            value=extraction.description.value,
            status=extraction.description.status,
            evidence_ids=remap_ids(extraction.description.evidence_ids),
            confidence=extraction.description.confidence,
            notes=extraction.description.notes,
        ),
        valid_evidence,
    )
    products = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.products
        ],
        valid_evidence,
    )
    industries = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.industries
        ],
        valid_evidence,
    )
    technology = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.technology_and_ai
        ],
        valid_evidence,
    )
    growth = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.growth_signals
        ],
        valid_evidence,
    )
    challenges = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.challenges
        ],
        valid_evidence,
    )
    hiring = _collect_fact_list(
        [
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            )
            for fact in extraction.hiring_signals
        ],
        valid_evidence,
    )
    single_fields = {
        "customers": extraction.customers,
        "business_model": extraction.business_model,
        "value_proposition": extraction.value_proposition,
        "company_stage": extraction.company_stage,
        "funding_context": extraction.funding_context,
    }
    singles = {
        name: _fact_payload(
            Fact(
                value=fact.value,
                status=fact.status,
                evidence_ids=remap_ids(fact.evidence_ids),
                confidence=fact.confidence,
                notes=fact.notes,
            ),
            valid_evidence,
        )
        for name, fact in single_fields.items()
    }
    all_facts = [
        description,
        *products,
        *industries,
        *technology,
        *growth,
        *challenges,
        *hiring,
        *singles.values(),
    ]
    verified_facts = [
        fact for fact in all_facts if fact["status"] == "verified" and fact["value"]
    ]
    inferences = [fact for fact in all_facts if fact["status"] == "inferred" and fact["value"]]
    unknowns = [
        field
        for field, value in (
            ("description", description),
            ("products", products[0] if products else {}),
            ("customers", singles["customers"]),
            ("business_model", singles["business_model"]),
            ("value_proposition", singles["value_proposition"]),
            ("technology_and_ai", technology[0] if technology else {}),
            ("company_stage", singles["company_stage"]),
            ("funding_context", singles["funding_context"]),
        )
        if not value or value.get("status") == "unknown"
    ]
    confidence_values = [
        fact["confidence"]
        for fact in all_facts
        if fact["status"] in {"verified", "inferred"} and fact["value"]
    ]
    overall = round(sum(confidence_values) / len(confidence_values), 3) if confidence_values else 0.0
    findings = {
        "description": description["value"],
        "products": [fact["value"] for fact in products if fact["value"]],
        "customers": singles["customers"]["value"],
        "industries": [fact["value"] for fact in industries if fact["value"]],
        "business_model": singles["business_model"]["value"],
        "value_proposition": singles["value_proposition"]["value"],
        "technology_and_ai": [fact["value"] for fact in technology if fact["value"]],
        "company_stage": singles["company_stage"]["value"],
        "funding_context": singles["funding_context"]["value"],
        "growth_signals": [fact["value"] for fact in growth if fact["value"]],
        "challenges": [fact["value"] for fact in challenges if fact["value"]],
        "hiring_signals": [fact["value"] for fact in hiring if fact["value"]],
        "facts": {
            "description": description,
            "products": products,
            "customers": singles["customers"],
            "industries": industries,
            "business_model": singles["business_model"],
            "value_proposition": singles["value_proposition"],
            "technology_and_ai": technology,
            "company_stage": singles["company_stage"],
            "funding_context": singles["funding_context"],
            "growth_signals": growth,
            "challenges": challenges,
            "hiring_signals": hiring,
        },
        "verified_facts": verified_facts,
        "inferences": inferences,
        "unknowns": unknowns,
        "rejected_evidence": rejected,
        "page_errors": page_errors or [],
        "provider": provider_name,
        "model": model,
        "fallback_note": fallback_note,
        "confidence": overall,
    }
    return {
        "findings": findings,
        "evidence": list(valid_evidence.values()),
        "confidence": overall,
        "description": description["value"],
        "products": findings["products"],
        "customers": findings["customers"],
        "industries": findings["industries"],
        "business_model": findings["business_model"],
        "value_proposition": findings["value_proposition"],
        "technologies": findings["technology_and_ai"],
        "company_stage": findings["company_stage"],
        "funding_context": findings["funding_context"],
        "growth_signals": findings["growth_signals"],
        "challenges": findings["challenges"],
        "hiring_signals": findings["hiring_signals"],
    }


def _heuristic_extraction(pages: list[dict]) -> tuple[ResearchExtraction, str]:
    page = pages[0]
    quote = page.get("meta_description") or ""
    if not quote:
        for line in (page.get("text") or "").splitlines():
            if len(line.strip()) >= 40:
                quote = line.strip()
                break
    quote = quote[:500]
    if not quote:
        return ResearchExtraction(), "No usable page text was found."
    evidence = [
        {
            "id": "E1",
            "page_id": page["page_id"],
            "quote": quote,
            "claim": "Homepage description",
            "confidence": 0.6,
        }
    ]
    extraction = ResearchExtraction(
        evidence=evidence,
        description=Fact(
            value=quote,
            status="verified",
            evidence_ids=["E1"],
            confidence=0.6,
            notes="Extracted deterministically from the homepage; AI extraction was unavailable.",
        ),
    )
    return extraction, "AI extraction was unavailable; only homepage evidence was retained."


async def _extract_with_ai(
    db: Session, startup: Startup, pages: list[dict]
) -> tuple[ResearchExtraction | None, str | None, str | None, str]:
    router = AIRouter(db)
    if not router.available("founder_research"):
        return None, None, None, "No AI provider is configured for founder research."
    prompt_pages = []
    for page in pages:
        prompt_pages.append(
            "\n".join(
                [
                    f"PAGE_ID: {page['page_id']}",
                    f"URL: {page['url']}",
                    f"TITLE: {page.get('title', '')}",
                    f"META DESCRIPTION: {page.get('meta_description', '')}",
                    "TEXT:",
                    wrap_untrusted(
                        f"founder_page_{page['page_id'].lower()}",
                        page.get("text", "")[:14000],
                        max_chars=15000,
                    ),
                ]
            )
        )
    messages = [
        {"role": "system", "content": FOUNDER_RESEARCH_SYSTEM},
        {
            "role": "user",
            "content": FOUNDER_RESEARCH_USER.format(
                company=startup.name,
                website=startup.website,
                funding_context=" ".join(
                    filter(
                        None,
                        [
                            startup.funding_round,
                            startup.funding_amount,
                            startup.funding_date_text,
                        ],
                    )
                )
                or "unknown",
                schema=json.dumps(ResearchExtraction.model_json_schema()),
                pages="\n\n".join(prompt_pages),
            ),
        },
    ]
    try:
        extraction, provider = await router.generate_structured(
            "founder_research",
            messages,
            ResearchExtraction,
            temperature=0.1,
        )
    except ProviderError as exc:
        return None, None, None, f"AI provider failed: {exc.message}"
    return extraction, provider.name, provider.model, ""


def page_fingerprint(pages: list[dict]) -> list[tuple[str, str]]:
    return sorted(
        (page.get("url", ""), page.get("content_hash", ""))
        for page in pages
        if page.get("status") == "ok"
    )


def latest_research(db: Session, startup_id: int) -> StartupResearch | None:
    return db.scalar(
        select(StartupResearch)
        .where(StartupResearch.startup_id == startup_id)
        .order_by(StartupResearch.id.desc())
    )


async def research_startup(
    db: Session,
    startup: Startup,
    *,
    client: httpx.AsyncClient | None = None,
    force: bool = False,
) -> dict:
    discovery = await discover_pages(startup, client=client)
    existing = latest_research(db, startup.id)
    new_pages = discovery.get("pages", [])
    new_fingerprint = page_fingerprint(new_pages)
    if (
        existing is not None
        and not force
        and existing.status in {"completed", "partial"}
        and existing.page_count > 0
        and existing.pages
        and page_fingerprint(existing.pages) == new_fingerprint
    ):
        startup.research_status = existing.status
        db.commit()
        return {"research": existing, "unchanged": True, "discovery": discovery}
    if existing is None:
        research = StartupResearch(startup_id=startup.id)
        db.add(research)
        db.flush()
    else:
        research = existing
    research.status = "running"
    startup.research_status = "running"
    db.commit()

    page_errors = list(discovery.get("errors") or [])
    pages = [dict(page, page_id=f"P{index}") for index, page in enumerate(new_pages, start=1)]
    source_urls = [page["url"] for page in pages]
    research.pages = pages
    research.source_urls = source_urls
    research.page_count = len(pages)

    if not pages:
        research.status = "blocked" if discovery.get("status") == "blocked" else "failed"
        research.error = "; ".join(page_errors)[:3000] or "No public pages could be retrieved."
        research.review_status = "draft"
        startup.research_status = research.status
        research.researched_at = utcnow()
        db.commit()
        db.refresh(research)
        return {"research": research, "unchanged": False, "discovery": discovery}

    extraction, provider_name, model, ai_note = await _extract_with_ai(db, startup, pages)
    fallback_note = ai_note
    if extraction is None:
        extraction, heuristic_note = _heuristic_extraction(pages)
        fallback_note = "; ".join(
            value for value in (ai_note, heuristic_note) if value
        )
    result = _result_payload(
        extraction,
        pages,
        provider_name=provider_name,
        model=model,
        page_errors=page_errors,
        fallback_note=fallback_note,
    )
    if page_errors or extraction is None or fallback_note:
        research.status = "partial"
    else:
        research.status = "completed"
    injection_flags = sorted(
        {
            flag
            for page in pages
            for flag in (
                page.get("injection_flags")
                or scan_injection(page.get("text", ""))
            )
        }
    )
    research.findings = result["findings"]
    research.evidence = result["evidence"]
    research.confidence = result["confidence"]
    research.description = result["description"]
    research.products = result["products"]
    research.customers = result["customers"]
    research.industry = ", ".join(result["industries"])
    research.business_model = result["business_model"][:120]
    research.value_proposition = result["value_proposition"]
    research.technologies = result["technologies"]
    research.growth_stage = result["company_stage"][:120]
    research.funding_context = result["funding_context"]
    research.growth_signals = result["growth_signals"]
    research.challenges = result["challenges"]
    research.hiring_signals = result["hiring_signals"]
    research.injection_flags = injection_flags
    research.review_status = "needs_review" if injection_flags else "draft"
    research.review_notes = ""
    research.reviewed_at = None
    research.manual_overrides = []
    research.provider_name = provider_name
    research.model = model
    research.prompt_version = PROMPT_VERSIONS["founder_research"]
    research.error = "; ".join(filter(None, [*page_errors, fallback_note]))[:3000]
    research.researched_at = utcnow()
    startup.research_status = research.status
    db.commit()
    db.refresh(research)
    log_activity(
        db,
        "founder_research_completed",
        f"Researched {startup.name}: {research.status}, {len(result['evidence'])} evidence item(s).",
        meta={
            "startup_id": startup.id,
            "research_id": research.id,
            "status": research.status,
            "pages": len(pages),
            "evidence": len(result["evidence"]),
            "injection_flags": injection_flags,
        },
    )
    return {"research": research, "unchanged": False, "discovery": discovery}


def apply_manual_update(db: Session, research: StartupResearch, payload: ResearchUpdate) -> StartupResearch:
    values = payload.model_dump(exclude_unset=True)
    findings = dict(research.findings or {})
    facts = findings.setdefault("facts", {})
    manual = set(research.manual_overrides or [])

    def manual_fact(value: str) -> dict:
        return {
            "value": value,
            "status": "inferred" if value else "unknown",
            "evidence_ids": [],
            "confidence": 0.5 if value else 0.0,
            "notes": "Manually edited; not independently evidenced.",
        }
    if "description" in values:
        description = textutils.normalize_ws(values["description"] or "")[:5000]
        findings["description"] = description
        facts["description"] = manual_fact(description)
        manual.add("description")
        research.description = description
    if "products" in values:
        products = [textutils.normalize_ws(item)[:500] for item in values["products"] or [] if item]
        findings["products"] = products
        facts["products"] = [manual_fact(item) for item in products]
        research.products = products
        manual.add("products")
    if "customers" in values:
        customers = textutils.normalize_ws(values["customers"] or "")[:5000]
        findings["customers"] = customers
        facts["customers"] = manual_fact(customers)
        research.customers = customers
        manual.add("customers")
    if "industries" in values:
        industries = [textutils.normalize_ws(item)[:300] for item in values["industries"] or [] if item]
        findings["industries"] = industries
        facts["industries"] = [manual_fact(item) for item in industries]
        research.industry = ", ".join(industries)
        manual.add("industries")
    if "business_model" in values:
        model = textutils.normalize_ws(values["business_model"] or "")[:120]
        findings["business_model"] = model
        facts["business_model"] = manual_fact(model)
        research.business_model = model
        manual.add("business_model")
    if "value_proposition" in values:
        value = textutils.normalize_ws(values["value_proposition"] or "")[:5000]
        findings["value_proposition"] = value
        facts["value_proposition"] = manual_fact(value)
        research.value_proposition = value
        manual.add("value_proposition")
    if "technologies" in values:
        technologies = [textutils.normalize_ws(item)[:300] for item in values["technologies"] or [] if item]
        findings["technology_and_ai"] = technologies
        facts["technology_and_ai"] = [manual_fact(item) for item in technologies]
        research.technologies = technologies
        manual.add("technologies")
    if "company_stage" in values:
        stage = textutils.normalize_ws(values["company_stage"] or "")[:120]
        findings["company_stage"] = stage
        facts["company_stage"] = manual_fact(stage)
        research.growth_stage = stage
        manual.add("company_stage")
    if "funding_context" in values:
        context = textutils.normalize_ws(values["funding_context"] or "")[:5000]
        findings["funding_context"] = context
        facts["funding_context"] = manual_fact(context)
        research.funding_context = context
        manual.add("funding_context")
    if "growth_signals" in values:
        signals = [textutils.normalize_ws(item)[:500] for item in values["growth_signals"] or [] if item]
        findings["growth_signals"] = signals
        facts["growth_signals"] = [manual_fact(item) for item in signals]
        research.growth_signals = signals
        manual.add("growth_signals")
    if "challenges" in values:
        challenges = [textutils.normalize_ws(item)[:500] for item in values["challenges"] or [] if item]
        findings["challenges"] = challenges
        facts["challenges"] = [manual_fact(item) for item in challenges]
        research.challenges = challenges
        manual.add("challenges")
    if "hiring_signals" in values:
        signals = [textutils.normalize_ws(item)[:500] for item in values["hiring_signals"] or [] if item]
        findings["hiring_signals"] = signals
        facts["hiring_signals"] = [manual_fact(item) for item in signals]
        research.hiring_signals = signals
        manual.add("hiring_signals")
    if "review_notes" in values:
        research.review_notes = textutils.normalize_ws(values["review_notes"] or "")[:3000]
    findings["manual_overrides"] = sorted(manual)
    research.findings = findings
    research.manual_overrides = sorted(manual)
    research.review_status = "draft"
    research.reviewed_at = None
    db.commit()
    db.refresh(research)
    log_activity(
        db,
        "founder_research_edited",
        f"Manually edited research for startup #{research.startup_id}.",
        meta={"research_id": research.id, "fields": sorted(manual)},
    )
    return research


def approve_research(
    db: Session, research: StartupResearch, notes: str = ""
) -> StartupResearch:
    if research.status not in {"completed", "partial"}:
        from app.core.errors import ValidationFailure

        raise ValidationFailure("Only completed or partially completed research can be approved.")
    research.review_status = "approved"
    research.review_notes = textutils.normalize_ws(notes)[:3000]
    research.reviewed_at = utcnow()
    db.commit()
    db.refresh(research)
    log_activity(
        db,
        "founder_research_approved",
        f"Approved research for startup #{research.startup_id}.",
        meta={"research_id": research.id},
    )
    return research


def serialize_research(research: StartupResearch, *, include_pages: bool = False) -> dict:
    payload = {
        "id": research.id,
        "startup_id": research.startup_id,
        "status": research.status,
        "review_status": research.review_status,
        "review_notes": research.review_notes,
        "reviewed_at": iso(research.reviewed_at),
        "page_count": research.page_count,
        "source_urls": research.source_urls or [],
        "findings": research.findings or {},
        "evidence": research.evidence or [],
        "confidence": research.confidence,
        "description": research.description,
        "products": research.products or [],
        "customers": research.customers,
        "industry": research.industry,
        "business_model": research.business_model,
        "value_proposition": research.value_proposition,
        "technologies": research.technologies or [],
        "growth_stage": research.growth_stage,
        "funding_context": research.funding_context,
        "growth_signals": research.growth_signals or [],
        "challenges": research.challenges or [],
        "hiring_signals": research.hiring_signals or [],
        "injection_flags": research.injection_flags or [],
        "manual_overrides": research.manual_overrides or [],
        "provider_name": research.provider_name,
        "model": research.model,
        "prompt_version": research.prompt_version,
        "error": research.error,
        "researched_at": iso(research.researched_at),
        "created_at": iso(research.created_at),
        "updated_at": iso(research.updated_at),
    }
    if include_pages:
        payload["pages"] = research.pages or []
    return payload
