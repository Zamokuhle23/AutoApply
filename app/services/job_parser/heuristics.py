from __future__ import annotations

import re

from app.schemas.job import JobRequirements
from app.services import textutils


def _dedupe(items: list[str], limit: int = 30) -> list[str]:
    cleaned = []
    for item in items:
        value = textutils.normalize_ws(item)
        value = value.lstrip("-*•· ").strip()
        if 2 < len(value) <= 500 and value.lower() not in {existing.lower() for existing in cleaned}:
            cleaned.append(value)
    return cleaned[:limit]


def heuristic_requirements(title: str, description: str) -> JobRequirements:
    description = description or ""
    sections = textutils.split_sections(description)
    requirement_lines = sections.get("requirements", []) or []
    preferred_lines = sections.get("preferred", []) or []
    responsibility_lines = sections.get("responsibilities", []) or []

    all_bullets = textutils.bullets(description)
    if not requirement_lines:
        requirement_lines = [
            line
            for line in all_bullets
            if re.search(
                r"\b(must|required|require[sd]?|minimum|proficien|experience (?:with|in)|knowledge of|"
                r"familiar|degree|years?)\b",
                line,
                re.IGNORECASE,
            )
        ][:20]
    if not responsibility_lines:
        responsibility_lines = [
            line
            for line in all_bullets
            if re.search(r"\b(build|design|develop|manage|lead|support|own|create|maintain|collaborate)\b", line, re.I)
        ][:15]
    if not preferred_lines:
        preferred_lines = [
            line for line in all_bullets if re.search(r"\b(preferred|nice to have|bonus|plus)\b", line, re.I)
        ][:15]

    mandatory = [
        line
        for line in requirement_lines
        if re.search(r"\b(must|required|require[sd]?|minimum|at least|degree|years?|proficien|experience)\b", line, re.I)
    ] or requirement_lines
    preferred = [line for line in preferred_lines if line not in mandatory]

    req_text = "\n".join(requirement_lines)
    skills = textutils.extract_skills(f"{title}\n{description}")
    min_years = textutils.parse_min_years(req_text) or textutils.parse_min_years(description[:6000])
    education = [
        line
        for line in requirement_lines + all_bullets
        if re.search(r"\b(bachelor|master|phd|doctorate|degree|diploma)\b", line, re.I)
    ][:6]
    certifications = [
        line
        for line in requirement_lines + all_bullets
        if re.search(r"\b(certif\w*|license|licence|pmp|aws certified|azure certified|scrum master)\b", line, re.I)
    ][:6]
    questions: list[str] = []
    for line in description.splitlines():
        for match in re.findall(r"[^?]{5,}\?", line):
            question = textutils.normalize_ws(match).strip()
            if question and question not in questions:
                questions.append(question)
    questions = questions[:12]
    special = [
        line.strip()
        for line in description.splitlines()
        if re.search(r"\b(apply|application|portfolio|cover letter|include|submit|attach|provide)\b", line, re.I)
        and len(line.strip()) > 20
    ][:6]
    location_req = next(
        (
            line
            for line in description.splitlines()
            if re.search(r"\b(must (?:be )?(?:live|reside|located)|located in|onsite|on-site|hybrid)\b", line, re.I)
        ),
        "",
    )
    auth_req = next(
        (
            line
            for line in description.splitlines()
            if re.search(r"\b(authorized to work|work authorization|sponsorship|citizen|right to work)\b", line, re.I)
        ),
        "",
    )
    salary_line = next(
        (line.strip() for line in description.splitlines() if re.search(r"[$€£₹¥]\s?\d", line)),
        "",
    )

    if not mandatory and skills:
        mandatory = [f"Experience with {skill}" for skill in skills[:8]]

    return JobRequirements(
        mandatory_requirements=_dedupe(mandatory),
        preferred_requirements=_dedupe(preferred),
        responsibilities=_dedupe(responsibility_lines, 15),
        technical_skills=skills,
        experience_level=textutils.detect_seniority(f"{title}\n{description[:1500]}"),
        min_years_experience=min_years,
        education_requirements=_dedupe(education, 6),
        certification_requirements=_dedupe(certifications, 6),
        location_requirements=textutils.normalize_ws(location_req)[:300],
        work_authorization_requirements=textutils.normalize_ws(auth_req)[:300],
        salary_information=salary_line[:300],
        application_questions=_dedupe(questions, 12),
        special_instructions=_dedupe(special, 6),
        extraction_method="heuristic",
    )
