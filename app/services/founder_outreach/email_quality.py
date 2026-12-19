from __future__ import annotations

import re
from difflib import SequenceMatcher

from app.services import textutils
from app.services.founder_outreach.schemas import FounderEmailQuality

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
METRIC_RE = re.compile(
    r"(?P<token>[$€£]\s?\d[\d,.]*[kKmM]?|\b\d+(?:\.\d+)?\s?%|\b\d+(?:\.\d+)?\s?x\b|"
    r"\b\d[\d,]{2,}\b|\b\d+(?:\.\d+)?\s?(?:years?|yrs?)\b)"
)

GENERIC_OPENINGS = (
    "i came across",
    "i am impressed",
    "i'm impressed",
    "i hope this email finds you well",
    "i hope you are doing well",
    "i hope you're doing well",
    "your amazing startup",
    "your innovative company",
    "i would love to leverage my skills",
    "i am passionate about your mission",
    "i'm passionate about your mission",
)

RESEARCH_SUMMARY_PHRASES = (
    "is described as",
    "described as a",
    "positions itself",
    "the company positions",
    "the platform is described",
    "the product is described",
    "the company is a",
)

HEDGING_PHRASES = (
    "i'd be curious",
    "i would be curious",
    "one thing i'd",
    "one thing i would",
    "i'd love to",
    "i would love to",
    "i hope this email",
    "i think there could be",
)

GENERIC_PHRASES = (
    "amazing",
    "incredible",
    "groundbreaking",
    "cutting-edge",
    "revolutionary",
    "game changer",
    "synergy",
    "leverage my skills",
    "dream opportunity",
    "huge fan",
    "big fan",
    "innovative company",
    "world-class",
    "best-in-class",
)

INSIDER_USE = (
    "i have used",
    "i've used",
    "i used your",
    "i use your",
    "as a customer",
    "as an investor",
    "i spoke with your customers",
    "i talked to your customers",
    "your customers told me",
    "i know your team is struggling",
    "i noticed you are struggling",
    "your team is struggling",
)

CTA_TERMS = (
    "open to",
    "would you be",
    "interested in",
    "worth a",
    "short conversation",
    "quick conversation",
    "15-minute",
    "15 minute",
    "20-minute",
    "20 minute",
    "short chat",
    "quick chat",
    "connect",
    "explore whether",
)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "our", "are",
    "its", "it's", "can", "could", "would", "have", "has", "into", "about", "their",
}


def word_count(text: str) -> int:
    return len(re.findall(r"\b[\w’'-]+\b", text or ""))


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", (textutils.normalize_key(value or ""))).strip().lower()


def _tokens(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z][a-z0-9+#.\-]{2,}", (value or "").lower())
        if token not in STOPWORDS
    }


def _first_names(contact) -> list[str]:
    names = list(contact.founder_names or [])
    if not names and contact.name:
        names = [contact.name]
    result = []
    for name in names:
        parts = name.split()
        if parts:
            result.append(parts[0].strip(".,").lower())
    return result


def _allowed_numbers(profile: dict, research, opportunity) -> set[str]:
    corpus = " ".join(
        [
            " ".join(profile.get("capabilities") or []),
            profile.get("positioning", ""),
            research.description or "",
            " ".join(research.products or []),
            research.customers or "",
            research.business_model or "",
            research.value_proposition or "",
            research.funding_context or "",
            " ".join(research.growth_signals or []),
            " ".join(research.challenges or []),
            " ".join(research.hiring_signals or []),
            opportunity.title,
            opportunity.business_problem,
            opportunity.proposed_contribution,
            opportunity.expected_outcome,
            " ".join(item.get("quote", "") for item in (opportunity.evidence or [])),
        ]
    )
    return {
        re.sub(r"[^\d.]", "", token).replace(",", "").rstrip(".")
        for token in re.findall(r"\d[\d,.]*", corpus)
        if re.sub(r"[^\d.]", "", token)
    }


def _unsupported_metrics(text: str, allowed: set[str]) -> list[str]:
    issues = []
    for match in METRIC_RE.finditer(text or ""):
        token = match.group("token").strip()
        number = re.sub(r"[^\d.]", "", token).replace(",", "").rstrip(".")
        if not number:
            continue
        if re.fullmatch(r"(?:19|20)\d{2}", number):
            continue
        if number in allowed:
            continue
        issues.append(f"Unsupported numeric claim: '{token}'")
    return list(dict.fromkeys(issues))


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _norm(left), _norm(right)).ratio()


def _body_dimensions(
    body: str,
    subject: str,
    contact,
    research,
    opportunity,
    profile: dict,
    evidence_ids: list[str],
    other_bodies: list[str],
) -> dict:
    lowered = body.lower()
    first_names = _first_names(contact)
    if contact.contact_type == "founder":
        greeting_ok = bool(first_names) and any(
            re.search(rf"\b(?:hi|hello|hey|dear)\s+{re.escape(name)}\b", lowered)
            for name in first_names
        )
    else:
        greeting_ok = bool(
            re.search(
                r"^(?:hi|hello|hey|dear)\s+[^\n]{0,100}\bteam\b",
                body.strip(),
                re.I,
            )
        )
    startup_terms = _tokens(
        " ".join(
            [
                research.description or "",
                " ".join(research.products or []),
                " ".join((research.findings or {}).get("industries", [])),
                opportunity.title,
            ]
        )
    )
    body_terms = _tokens(body)
    startup_overlap = len(startup_terms & body_terms)
    opportunity_terms = _tokens(
        f"{opportunity.title} {opportunity.proposed_contribution} {opportunity.business_problem}"
    )
    opportunity_overlap = len(opportunity_terms & body_terms)
    selected_evidence = [
        item for item in (opportunity.evidence or []) if item.get("id") in set(evidence_ids)
    ]
    evidence_score = 0
    if selected_evidence:
        evidence_score = 55 + min(35, 10 * len(selected_evidence))
        quotes_text = " ".join(item.get("quote", "") for item in selected_evidence)
        if _tokens(quotes_text) & body_terms:
            evidence_score += 10
    evidence_score = min(100, evidence_score)
    personalization = min(
        100,
        20 + min(50, 10 * startup_overlap) + min(30, 8 * opportunity_overlap),
    )
    opportunity_relevance = min(100, 25 + 12 * opportunity_overlap)
    cta_ok = any(term in lowered[-900:] for term in CTA_TERMS)
    wc = word_count(body)
    if 90 <= wc <= 170:
        conciseness = 100
    elif 70 <= wc <= 190:
        conciseness = 80
    elif 60 <= wc <= 210:
        conciseness = 55
    else:
        conciseness = 20
    generic_hits = [phrase for phrase in GENERIC_PHRASES if phrase in lowered]
    summary_hits = [phrase for phrase in RESEARCH_SUMMARY_PHRASES if phrase in lowered]
    hedging_hits = [phrase for phrase in HEDGING_PHRASES if phrase in lowered]
    profession = 100 - min(60, 15 * len(generic_hits))
    profession -= min(30, 12 * len(summary_hits) + 10 * len(hedging_hits))
    if any(opening in lowered[:260] for opening in GENERIC_OPENINGS):
        profession -= 30
    similarity = 0.0
    opening_similarity = 0.0
    for other in other_bodies:
        similarity = max(similarity, _similarity(body, other))
        opening_similarity = max(
            opening_similarity, _similarity(body[:220], other[:220])
        )
    return {
        "greeting_ok": greeting_ok,
        "cta_ok": cta_ok,
        "word_count": wc,
        "startup_overlap": startup_overlap,
        "opportunity_overlap": opportunity_overlap,
        "selected_evidence": selected_evidence,
        "dimensions": {
            "personalization": personalization,
            "evidence_grounding": evidence_score,
            "opportunity_relevance": opportunity_relevance,
            "conciseness": conciseness,
            "professional_tone": max(0, profession),
            "credibility": min(
                100,
                50
                + min(30, 10 * len(selected_evidence))
                + min(20, 3 * startup_overlap),
            ),
        },
        "similarity": round(similarity, 3),
        "opening_similarity": round(opening_similarity, 3),
        "generic_hits": generic_hits,
        "summary_hits": summary_hits,
        "hedging_hits": hedging_hits,
    }


def deterministic_evaluate(
    *,
    subject: str,
    body: str,
    contact,
    research,
    opportunity,
    profile: dict,
    evidence_ids: list[str],
    other_bodies: list[str],
) -> dict:
    hard_failures: list[str] = []
    flags: list[str] = []
    lowered = body.lower()
    if not subject.strip():
        hard_failures.append("Subject is missing.")
    if len(subject) > 140:
        flags.append("Subject is unusually long.")
    if not body.strip():
        hard_failures.append("Body is missing.")
    if not contact.email or not EMAIL_RE.match(contact.email):
        hard_failures.append("Recipient email is invalid.")
    if contact.contact_type == "founder":
        if contact.review_required:
            hard_failures.append("Recipient still requires identity review.")
        if not _first_names(contact):
            hard_failures.append("Recipient founder name is missing.")
    elif contact.contact_type not in {"company_inbox", "team_member"}:
        hard_failures.append("Recipient type is not eligible for outreach.")
    valid_evidence_ids = {
        item.get("id") for item in (opportunity.evidence or []) if item.get("id")
    }
    selected_ids = [value for value in evidence_ids if value in valid_evidence_ids]
    if not selected_ids:
        hard_failures.append("No valid opportunity evidence is referenced.")

    allowed_numbers = _allowed_numbers(profile, research, opportunity)
    metric_issues = _unsupported_metrics(f"{subject}\n{body}", allowed_numbers)
    hard_failures.extend(metric_issues)
    for phrase in INSIDER_USE:
        if phrase in lowered:
            hard_failures.append(f"Email implies product/customer/insider experience: '{phrase}'.")
            break
    for phrase in GENERIC_OPENINGS:
        if phrase in lowered[:320]:
            hard_failures.append(f"Generic opening: '{phrase}'.")
            break

    dims = _body_dimensions(
        body,
        subject,
        contact,
        research,
        opportunity,
        profile,
        selected_ids,
        other_bodies,
    )
    if not dims["greeting_ok"]:
        hard_failures.append("Email does not greet the founder by name.")
    if not dims["cta_ok"]:
        hard_failures.append("Email has no clear, low-pressure call to action.")
    if dims["word_count"] < 70:
        hard_failures.append("Email is too short to communicate the opportunity.")
    if dims["word_count"] > 210:
        hard_failures.append("Email is too long.")
    if dims["startup_overlap"] < 2:
        flags.append("Few startup-specific terms appear in the email.")
    if dims["opening_similarity"] >= 0.85 and other_bodies:
        flags.append("Opening is too similar to another campaign email.")
    if dims["similarity"] >= 0.78 and other_bodies:
        flags.append("Email body is too similar to another campaign email.")
    if len(re.findall("\u2014", body)) > 1:
        flags.append("More than one em dash.")
    if dims["generic_hits"]:
        flags.append("Generic/flattery phrases present: " + ", ".join(dims["generic_hits"]))
    style_issues = []
    if dims["summary_hits"]:
        style_issues.append(
            "Research-summary phrasing present: " + ", ".join(dims["summary_hits"])
        )
    if dims["hedging_hits"]:
        style_issues.append(
            "Hedging phrasing present: " + ", ".join(dims["hedging_hits"])
        )
    flags.extend(style_issues)
    if dims["similarity"] >= 0.78 or dims["opening_similarity"] >= 0.85:
        dims["dimensions"]["personalization"] = min(
            dims["dimensions"]["personalization"], 55
        )
    return {
        **dims,
        "hard_failures": list(dict.fromkeys(hard_failures)),
        "flags": list(dict.fromkeys(flags)),
        "selected_evidence_ids": selected_ids,
        "metric_issues": metric_issues,
        "style_issues": style_issues,
    }


def combine_quality(
    ai: FounderEmailQuality | None,
    deterministic: dict,
    *,
    threshold: int,
    ai_error: str = "",
) -> dict:
    ai_scores = {
        "personalization": ai.personalization if ai else 0,
        "evidence_grounding": ai.evidence_grounding if ai else 0,
        "opportunity_relevance": ai.opportunity_relevance if ai else 0,
        "naturalness": ai.naturalness if ai else 70,
        "clarity": ai.clarity if ai else 70,
        "conciseness": ai.conciseness if ai else 0,
        "professional_tone": ai.professional_tone if ai else 0,
        "credibility": ai.credibility if ai else 0,
    }
    det = deterministic["dimensions"]
    dimensions = {
        "personalization": min(
            ai_scores["personalization"] or det["personalization"],
            det["personalization"],
        ),
        "evidence_grounding": min(
            ai_scores["evidence_grounding"] or det["evidence_grounding"],
            det["evidence_grounding"],
        ),
        "opportunity_relevance": min(
            ai_scores["opportunity_relevance"] or det["opportunity_relevance"],
            det["opportunity_relevance"],
        ),
        "naturalness": ai_scores["naturalness"],
        "clarity": ai_scores["clarity"],
        "conciseness": min(
            ai_scores["conciseness"] or det["conciseness"], det["conciseness"]
        ),
        "professional_tone": min(
            ai_scores["professional_tone"] or det["professional_tone"],
            det["professional_tone"],
        ),
        "credibility": min(
            ai_scores["credibility"] or det["credibility"],
            det["credibility"],
        ),
    }
    issues = list(dict.fromkeys([*(ai.issues if ai else []), *deterministic["hard_failures"], *deterministic["flags"]]))
    unsupported = list(
        dict.fromkeys(
            [
                *(ai.unsupported_claims if ai else []),
                *deterministic["metric_issues"],
            ]
        )
    )
    overall = round(sum(dimensions.values()) / len(dimensions))
    if deterministic["hard_failures"]:
        overall = min(overall, 45)
    if deterministic["similarity"] >= 0.78 or deterministic["opening_similarity"] >= 0.85:
        overall = min(overall, 55)
    if ai is None:
        overall = min(overall, 79)
        issues.append(ai_error or "AI quality evaluation was unavailable.")
    if unsupported:
        overall = min(overall, 60)
    style_issues = deterministic.get("style_issues", [])
    if style_issues:
        overall = min(overall, 74)
    review_flags = []
    if style_issues:
        review_flags.append("Research-summary or hedging language")
    if deterministic["hard_failures"]:
        review_flags.append("Hard validation failure")
    if unsupported:
        review_flags.append("Unsupported claim flagged")
    if deterministic["similarity"] >= 0.78 or deterministic["opening_similarity"] >= 0.85:
        review_flags.append("Campaign similarity")
    if overall < threshold:
        review_flags.append("Below quality threshold")
    approval_allowed = bool(
        not deterministic["hard_failures"]
        and not unsupported
        and overall >= threshold
        and deterministic["similarity"] < 0.78
        and deterministic["opening_similarity"] < 0.85
        and not style_issues
    )
    return {
        "dimensions": dimensions,
        "ai_dimensions": ai_scores,
        "deterministic": {
            "word_count": deterministic["word_count"],
            "startup_overlap": deterministic["startup_overlap"],
            "opportunity_overlap": deterministic["opportunity_overlap"],
            "similarity": deterministic["similarity"],
            "opening_similarity": deterministic["opening_similarity"],
            "hard_failures": deterministic["hard_failures"],
            "flags": deterministic["flags"],
            "style_issues": style_issues,
            "selected_evidence_ids": deterministic["selected_evidence_ids"],
        },
        "overall": max(0, min(100, overall)),
        "threshold": threshold,
        "issues": issues,
        "unsupported_claims": unsupported,
        "review_flags": list(dict.fromkeys(review_flags)),
        "approval_allowed": approval_allowed,
        "why_this_startup": ai.why_this_startup if ai else "",
        "why_this_founder": ai.why_this_founder if ai else "",
        "business_opportunity": ai.business_opportunity if ai else "",
        "skills_relevance": ai.skills_relevance if ai else "",
        "evidence_support": ai.evidence_support if ai else "",
        "ai_error": ai_error,
    }


def campaign_similarity(body: str, other_bodies: list[str]) -> dict:
    similarity = 0.0
    opening = 0.0
    for other in other_bodies:
        similarity = max(similarity, _similarity(body, other))
        opening = max(opening, _similarity(body[:220], other[:220]))
    warning = ""
    if opening >= 0.85:
        warning = "Opening is too similar to another campaign email."
    elif similarity >= 0.78:
        warning = "Body is too similar to another campaign email."
    return {"body": round(similarity, 3), "opening": round(opening, 3), "warning": warning}
