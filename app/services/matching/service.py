from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import FIT_NARRATIVE_SYSTEM, FIT_NARRATIVE_USER
from app.ai.router import AIRouter
from app.core.errors import ProviderError
from app.core.timeutils import utcnow
from app.db.models import Job
from app.schemas.job import JobRequirements, MatchBreakdown, MatchResult
from app.schemas.profile import ProfileData
from app.services import textutils
from app.services.activity import log_activity
from app.services.jobs_service import requirements_of
from app.services.profile_service import profile_data, profile_text
from app.services.settings_service import get_scoring_weights
from datetime import datetime

MONTHS = {
    name: index
    for index, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
    )
}


class FitNarrative(BaseModel):
    summary: str = ""


def _parse_month(value: str, *, is_end: bool) -> int | None:
    text = (value or "").strip().lower()
    if not text or re.search(r"present|current|now|ongoing", text):
        today = date.today()
        return today.year * 12 + today.month
    match = re.search(r"\b(19|20)\d{2}\b", text)
    if not match:
        return None
    year = int(match.group(0))
    month = 1
    month_match = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text)
    if month_match:
        month = MONTHS[month_match.group(1)]
    elif numeric := re.search(r"[/-](\d{1,2})(?:[/-]|$)", text):
        month = max(1, min(12, int(numeric.group(1))))
    if is_end:
        return year * 12 + month + 1
    return year * 12 + month


def experience_months(data: ProfileData) -> int:
    months: set[int] = set()
    for item in data.experience:
        start = _parse_month(item.start_date, is_end=False)
        end = _parse_month(item.end_date, is_end=True)
        if start is None:
            continue
        if end is None or end < start:
            end = start + 1
        months.update(range(start, min(end, start + 600)))
    return len(months)


def candidate_years(data: ProfileData) -> float | None:
    if data.years_experience is not None and data.years_experience >= 0:
        return float(data.years_experience)
    months = experience_months(data)
    if months:
        return round(months / 12, 1)
    return None


def _profile_skills(data: ProfileData) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for skill in data.skills:
        canonical = skill.name.strip()
        if not canonical:
            continue
        for alias in {canonical, *textutils.SKILL_ALIASES.get(canonical, [])}:
            mapping[alias.lower()] = canonical
    return mapping


def _skill_match(skill: str, aliases: dict[str, str]) -> str | None:
    needle = textutils.compact_key(skill)
    if not needle:
        return None
    for alias, canonical in aliases.items():
        alias_key = textutils.compact_key(alias)
        if alias_key and alias_key == needle:
            return canonical
    return None


def _supported(requirement: str, evidence: str, aliases: dict[str, str]) -> bool:
    if any(_skill_match(name, aliases) for name in textutils.extract_skills(requirement)):
        return True
    return textutils.coverage(requirement, evidence) >= 0.34


def _recommendation(score: int, mandatory_ratio: float) -> str:
    if score >= 75 and mandatory_ratio >= 0.7:
        return "strong_match"
    if score >= 50 or mandatory_ratio >= 0.6:
        return "possible_match"
    return "poor_match"


def evaluate(job: Job, data: ProfileData, weights: dict[str, float]) -> MatchResult:
    reqs = requirements_of(job)
    evidence_text = profile_text(data)
    aliases = _profile_skills(data)
    strong: list[str] = []
    weak: list[str] = []
    missing: list[str] = []
    unknown: list[str] = []

    required_skills = list(reqs.technical_skills)
    for requirement in reqs.mandatory_requirements:
        required_skills.extend(textutils.extract_skills(requirement))
    required_skills = list(dict.fromkeys(required_skills))

    if required_skills:
        matched = [skill for skill in required_skills if _skill_match(skill, aliases)]
        unmatched = [skill for skill in required_skills if not _skill_match(skill, aliases)]
        skills_score = len(matched) / len(required_skills)
        for skill in matched[:8]:
            strong.append(f"Skill '{skill}' is present in your profile.")
        for skill in unmatched[:8]:
            weak.append(f"Skill '{skill}' appears in the job but not in your profile.")
    else:
        skills_score = 0.5
        unknown.append("The job listing did not state technical skills explicitly.")

    mandatory_supported = 0
    for requirement in reqs.mandatory_requirements:
        if _supported(requirement, evidence_text, aliases):
            mandatory_supported += 1
        else:
            missing.append(requirement)
    mandatory_ratio = (
        mandatory_supported / len(reqs.mandatory_requirements) if reqs.mandatory_requirements else 1.0
    )
    for requirement in reqs.mandatory_requirements[:8]:
        if _supported(requirement, evidence_text, aliases):
            strong.append(f"Evidence for mandatory requirement: {requirement[:160]}")

    years = candidate_years(data)
    if reqs.min_years_experience is not None:
        if years is None:
            experience_score = 0.5
            unknown.append(
                f"The job asks for {reqs.min_years_experience:g}+ years; your profile has no explicit total."
            )
        else:
            experience_score = min(1.0, years / reqs.min_years_experience) if reqs.min_years_experience else 1.0
            if years >= reqs.min_years_experience:
                strong.append(
                    f"About {years:g} years of experience versus {reqs.min_years_experience:g} requested."
                )
            else:
                weak.append(
                    f"About {years:g} years of experience versus {reqs.min_years_experience:g} requested."
                )
    else:
        experience_score = 0.7 if years else 0.5
        unknown.append("The job listing did not state a minimum number of years.")

    if reqs.education_requirements:
        education_hits = [
            item
            for item in data.education
            if any(
                word in f"{item.degree} {item.field} {item.institution}".lower()
                for word in ("bachelor", "master", "phd", "degree", "science", "engineering")
            )
        ]
        if education_hits:
            education_score = 1.0
            strong.append(f"Education requirement supported by: {education_hits[0].institution or education_hits[0].degree}.")
        elif data.education:
            education_score = 0.7
            weak.append("Your education records do not clearly match the requested qualification.")
        else:
            education_score = 0.5
            unknown.append("The job mentions education requirements and your profile has none listed.")
    else:
        education_score = 1.0

    job_location = (job.location or "").lower()
    target_locations = [loc.lower() for loc in data.preferences.target_locations if loc]
    if job.work_mode == "remote":
        location_score = 1.0
        strong.append("The role is remote.")
    elif job_location and (
        any(loc in job_location or job_location in loc for loc in target_locations)
        or (data.location and (data.location.lower() in job_location or job_location in data.location.lower()))
    ):
        location_score = 1.0
        strong.append(f"Location '{job.location}' matches your profile or target locations.")
    elif data.preferences.willing_to_relocate:
        location_score = 0.8
        weak.append("Location is not your current one, but you indicated willingness to relocate.")
    elif reqs.location_requirements:
        location_score = 0.4
        weak.append("The job has location requirements that need confirmation.")
    else:
        location_score = 0.5
        unknown.append("Location compatibility is uncertain.")

    if reqs.work_authorization_requirements:
        if data.work_authorization:
            location_score = max(location_score, 0.7)
            strong.append("Your profile includes work authorization information; confirm it meets the requirement.")
        else:
            unknown.append(
                "The job mentions work authorization, which is not present in your profile."
            )

    candidate_level = "junior"
    if years is not None:
        if years >= 8:
            candidate_level = "senior"
        elif years >= 3:
            candidate_level = "mid"
    job_rank = textutils.seniority_rank(reqs.experience_level)
    candidate_rank = textutils.seniority_rank(candidate_level)
    if job_rank <= candidate_rank:
        seniority_score = 1.0
    elif job_rank - candidate_rank == 1:
        seniority_score = 0.6
        weak.append(
            f"The role reads as '{reqs.experience_level}' while your evidence suggests '{candidate_level}'."
        )
    else:
        seniority_score = 0.3
        weak.append(
            f"The role reads as '{reqs.experience_level}', notably above your evidenced level."
        )

    if reqs.preferred_requirements:
        preferred_hits = [
            requirement
            for requirement in reqs.preferred_requirements
            if _supported(requirement, evidence_text, aliases)
        ]
        preferred_score = len(preferred_hits) / len(reqs.preferred_requirements)
        for requirement in preferred_hits[:5]:
            strong.append(f"Preferred requirement supported: {requirement[:160]}")
    else:
        preferred_score = 1.0

    breakdown = MatchBreakdown(
        skills=round(skills_score, 3),
        experience=round(experience_score, 3),
        education=round(education_score, 3),
        location=round(location_score, 3),
        seniority=round(seniority_score, 3),
        preferred=round(preferred_score, 3),
    )
    weighted = (
        breakdown.skills * weights["skills"]
        + breakdown.experience * weights["experience"]
        + breakdown.education * weights["education"]
        + breakdown.location * weights["location"]
        + breakdown.seniority * weights["seniority"]
        + breakdown.preferred * weights["preferred"]
    )
    score = int(round(max(0.0, min(1.0, weighted)) * 100))

    summary = (
        f"{score}/100 estimate. "
        f"{len(strong)} supporting evidence point(s), {len(missing)} missing mandatory "
        f"requirement(s), {len(unknown)} item(s) requiring user confirmation."
    )
    return MatchResult(
        score=score,
        recommendation=_recommendation(score, mandatory_ratio),
        breakdown=breakdown,
        weights=weights,
        strong_evidence=list(dict.fromkeys(strong))[:20],
        weak_evidence=list(dict.fromkeys(weak))[:20],
        missing_mandatory=list(dict.fromkeys(missing))[:20],
        unknown_information=list(dict.fromkeys(unknown))[:20],
        summary=summary,
        method="deterministic",
    )


async def match_job(
    db: Session, job: Job, data: ProfileData, *, use_ai: bool = True
) -> MatchResult:
    weights = get_scoring_weights(db)
    result = evaluate(job, data, weights)
    if use_ai:
        router = AIRouter(db)
        if router.available("job_fit"):
            messages = [
                {"role": "system", "content": FIT_NARRATIVE_SYSTEM},
                {
                    "role": "user",
                    "content": FIT_NARRATIVE_USER.format(
                        schema=FitNarrative.model_json_schema(),
                        score=result.score,
                        strong="; ".join(result.strong_evidence[:6]) or "none",
                        weak="; ".join(result.weak_evidence[:6]) or "none",
                        missing="; ".join(result.missing_mandatory[:6]) or "none",
                        unknown="; ".join(result.unknown_information[:6]) or "none",
                    ),
                },
            ]
            try:
                narrative, provider = await router.generate_structured(
                    "job_fit", messages, FitNarrative
                )
                if narrative.summary.strip():
                    result.summary = narrative.summary.strip()[:1200]
                    result.method = "deterministic+ai"
                    meta = dict(job.raw or {})
                    meta["fit_provider"] = provider.name
                    meta["fit_model"] = provider.model
                    job.raw = meta
            except ProviderError as exc:
                log_activity(
                    db,
                    "fit_narrative_fallback",
                    f"Fit explanation kept deterministic (AI unavailable: {exc.message}).",
                    level="warning",
                    meta={"job_id": job.id, "error": exc.code},
                )

    job.fit = result.model_dump()
    job.fit_score = result.score
    if job.status == "discovered":
        job.status = "analyzed"
    job.updated_at = utcnow()
    db.commit()
    db.refresh(job)
    return result


async def analyze_all(db: Session, *, use_ai: bool = False) -> int:
    from app.services.profile_service import get_profile

    data = profile_data(get_profile(db))
    count = 0
    for job in db.scalars(select(Job)).all():
        await match_job(db, job, data, use_ai=use_ai)
        count += 1
    return count
