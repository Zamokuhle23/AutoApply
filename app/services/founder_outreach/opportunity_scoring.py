from __future__ import annotations

import re

from app.services import textutils
from app.services.founder_outreach.schemas import OpportunityCandidate

CATEGORY_TERMS = [
    "product",
    "operations",
    "sales",
    "revenue",
    "customer support",
    "customer experience",
    "data",
    "analytics",
    "internal workflow",
    "ai integration",
    "search",
    "discovery",
    "recommendation",
    "governance",
    "reliability",
    "infrastructure",
    "scalability",
]

CAPABILITY_TERMS = [
    "python",
    "fastapi",
    "django",
    "postgresql",
    "redis",
    "backend",
    "machine learning",
    "applied ai",
    "llm",
    "agent",
    "agentic",
    "nlp",
    "semantic search",
    "embedding",
    "rag",
    "retrieval",
    "data pipeline",
    "data processing",
    "architecture",
    "deployment",
    "production",
    "evaluation",
    "monitoring",
    "reliability",
    "governance",
    "responsible ai",
    "workflow",
    "integration",
]

GENERIC_PHRASES = (
    "ai could help",
    "leverage ai",
    "improve your business",
    "streamline operations",
    "unlock the power",
    "revolutionize",
    "cutting-edge ai",
    "game changer",
    "ai transformation",
)


def _clamp(value: int | float | None) -> int:
    try:
        return max(0, min(100, int(round(float(value or 0)))))
    except (TypeError, ValueError):
        return 0


def _text(candidate: OpportunityCandidate) -> str:
    return " ".join(
        [
            candidate.title,
            candidate.business_area,
            candidate.observed_context,
            candidate.opportunity,
            candidate.proposed_contribution,
            candidate.expected_outcome,
            candidate.why_skills_relevant,
            " ".join(candidate.relevant_skills),
        ]
    ).lower()


def _capability_alignment(candidate: OpportunityCandidate, profile: dict) -> int:
    candidate_text = _text(candidate)
    profile_text = " ".join(profile.get("capabilities") or []).lower()
    matched = {
        term
        for term in CAPABILITY_TERMS
        if term in profile_text and term in candidate_text
    }
    if not matched:
        return 0
    return min(100, 20 + 20 * len(matched))


def _specificity(candidate: OpportunityCandidate, research, evidence_count: int) -> int:
    score = 35
    combined = _text(candidate)
    # The research record does not carry the startup name; use product/industry facts as anchors.
    findings = research.findings or {}
    anchors = " ".join(
        [
            str(findings.get("description") or ""),
            " ".join(findings.get("products") or []),
            " ".join(findings.get("industries") or []),
        ]
    ).lower()
    anchor_terms = {
        term
        for term in re.findall(r"[a-z][a-z0-9\-]{3,}", anchors)
        if term not in {"with", "that", "this", "from", "their", "your", "have", "using"}
    }
    overlap = anchor_terms & set(re.findall(r"[a-z][a-z0-9\-]{3,}", combined))
    if overlap:
        score += min(20, 4 * len(overlap))
    if any(category in combined for category in CATEGORY_TERMS):
        score += 5
    if len(candidate.observed_context) >= 40:
        score += 10
    if len(candidate.proposed_contribution) >= 80:
        score += 10
    score += min(15, 5 * evidence_count)
    for phrase in GENERIC_PHRASES:
        if phrase in combined:
            score -= 20
    if re.search(r"\b(ai could|help improve|general ai|leverage ai)\b", candidate.title, re.I):
        score -= 25
    return max(0, min(100, score))


def score_opportunity(
    candidate: OpportunityCandidate,
    research,
    profile: dict,
) -> dict:
    evidence_map = {
        item.get("id"): item
        for item in (research.evidence or [])
        if item.get("id")
    }
    evidence_ids = list(
        dict.fromkeys(
            evidence_id
            for evidence_id in candidate.evidence_ids
            if evidence_id in evidence_map
        )
    )
    evidence_records = [evidence_map[evidence_id] for evidence_id in evidence_ids]
    evidence_confidence = (
        sum(float(item.get("confidence") or 0) for item in evidence_records)
        / len(evidence_records)
        if evidence_records
        else 0.0
    )
    evidence_strength = (
        min(100, 20 + 25 * len(evidence_records) + 20 * evidence_confidence)
        if evidence_records
        else 0
    )
    business_relevance = _clamp(candidate.business_relevance)
    technical_feasibility = _clamp(candidate.technical_feasibility)
    potential_impact = _clamp(candidate.potential_business_impact)
    capability_alignment = _capability_alignment(candidate, profile)
    specificity = _specificity(candidate, research, len(evidence_records))

    if not evidence_ids:
        business_relevance = min(business_relevance, 55)
    if capability_alignment < 30:
        technical_feasibility = min(technical_feasibility, 50)

    weights = {
        "business_relevance": 0.25,
        "evidence_strength": 0.25,
        "technical_feasibility": 0.15,
        "capability_alignment": 0.15,
        "potential_impact": 0.15,
        "specificity": 0.05,
    }
    overall = round(
        business_relevance * weights["business_relevance"]
        + evidence_strength * weights["evidence_strength"]
        + technical_feasibility * weights["technical_feasibility"]
        + capability_alignment * weights["capability_alignment"]
        + potential_impact * weights["potential_impact"]
        + specificity * weights["specificity"]
    )
    review_reasons = []
    if not evidence_records:
        overall = min(overall, 35)
        review_reasons.append("No valid supporting evidence.")
    elif evidence_strength < 50:
        overall = min(overall, 49)
        review_reasons.append("Low evidence strength.")
    if business_relevance < 50:
        overall = min(overall, 49)
        review_reasons.append("Business relevance is not established.")
    if capability_alignment < 30:
        overall = min(overall, 45)
        review_reasons.append("Weak alignment with the configured capabilities.")
    if specificity < 40:
        overall = min(overall, 50)
        review_reasons.append("Opportunity is too generic.")
    overall = max(0, min(100, overall))
    needs_review = bool(
        review_reasons
        or overall < 55
        or evidence_strength < 55
        or business_relevance < 50
    )
    return {
        "business_relevance": business_relevance,
        "evidence_strength": evidence_strength,
        "technical_feasibility": technical_feasibility,
        "capability_alignment": capability_alignment,
        "potential_impact": potential_impact,
        "specificity": specificity,
        "overall_score": overall,
        "evidence_confidence": round(evidence_confidence, 3),
        "evidence_ids": evidence_ids,
        "evidence": evidence_records,
        "weights": weights,
        "review_reasons": review_reasons,
        "needs_review": needs_review,
    }
