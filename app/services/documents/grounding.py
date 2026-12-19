from __future__ import annotations

import re

from app.schemas.document import DocumentContent, GeneratedAnswer
from app.schemas.profile import ProfileData
from app.services import textutils

METRIC_RE = re.compile(
    r"(?P<token>[$€£₹¥]\s?\d[\d,.]*[kKmM]?|\b\d+(?:\.\d+)?\s?%|\b\d+(?:\.\d+)?\s?x\b|"
    r"\b\d[\d,]{2,}\b|\b\d+(?:\.\d+)?\s?(?:years?|yrs?)\b)"
)


def _norm(value: str) -> str:
    return textutils.normalize_key(value)


def corpus(data: ProfileData) -> str:
    parts = [
        data.full_name,
        data.headline,
        data.summary,
        data.location,
        data.work_authorization,
        data.cover_letter_context,
        data.email,
        data.phone,
        data.linkedin,
        data.github,
        data.portfolio,
        " ".join(f"{skill.name} {skill.level} {skill.evidence}" for skill in data.skills),
        " ".join(
            f"{item.employer} {item.title} {item.start_date} {item.end_date} "
            + " ".join(item.responsibilities)
            + " "
            + " ".join(item.achievements)
            for item in data.experience
        ),
        " ".join(f"{e.institution} {e.degree} {e.field}" for e in data.education),
        " ".join(f"{c.name} {c.issuer} {c.date}" for c in data.certifications),
        " ".join(f"{p.name} {p.description} {' '.join(p.highlights)}" for p in data.projects),
    ]
    return "\n".join(part for part in parts if part)


def _number_key(value: str) -> str:
    cleaned = (value or "").replace(",", "").rstrip(".")
    try:
        number = float(cleaned)
    except ValueError:
        return cleaned
    if number.is_integer():
        return str(int(number))
    return f"{number:.6f}".rstrip("0").rstrip(".")


def unsupported_metrics(text: str, data: ProfileData) -> list[str]:
    known = corpus(data)
    known_numbers = {
        _number_key(value) for value in re.findall(r"\d[\d,.]*", known)
    }
    issues: list[str] = []
    for match in METRIC_RE.finditer(text or ""):
        token = match.group("token").strip()
        number = _number_key(re.sub(r"[^\d.]", "", token))
        if not number:
            continue
        if re.fullmatch(r"(?:19|20)\d{2}", number):
            continue
        if number in known_numbers:
            continue
        issues.append(f"Unverified number in generated text: '{token}'")
    return list(dict.fromkeys(issues))


def _match_experience(item, data: ProfileData):
    employer = _norm(item.employer)
    title = _norm(item.title)
    for entry in data.experience:
        entry_employer = _norm(entry.employer)
        entry_title = _norm(entry.title)
        if employer and entry_employer and employer == entry_employer:
            return entry
        if employer and entry_employer and (employer in entry_employer or entry_employer in employer):
            return entry
        if title and entry_title and title == entry_title and (
            not employer or not entry_employer or employer in entry_employer
        ):
            return entry
    return None


def _text_supported(text: str, data: ProfileData, threshold: float = 0.45) -> bool:
    tokens = textutils.keyword_tokens(text)
    if not tokens:
        return False
    evidence = corpus(data).lower()
    hits = sum(1 for token in tokens if token in evidence)
    return hits / len(tokens) >= threshold


def _supported_skill(name: str, data: ProfileData) -> bool:
    needle = textutils.compact_key(name)
    if not needle:
        return False
    haystack = " ".join(
        f"{skill.name} {skill.level} {skill.evidence}" for skill in data.skills
    )
    if textutils.coverage(name, haystack) >= 0.6:
        return True
    for skill in data.skills:
        key = textutils.compact_key(skill.name)
        if not key:
            continue
        if key == needle:
            return True
        for alias in textutils.SKILL_ALIASES.get(skill.name, []):
            if textutils.compact_key(alias) == needle:
                return True
    return False


def validate_content(content: DocumentContent, data: ProfileData) -> tuple[DocumentContent, list[str]]:
    """Reject or flag claims not evidenced by the verified profile."""
    issues: list[str] = []
    known_experience = []

    for generated in content.experience:
        match = _match_experience(generated, data)
        if match is None:
            issues.append(
                f"Removed experience entry not found in profile: "
                f"{generated.employer or generated.title or 'unknown'}."
            )
            continue
        if _norm(generated.start_date) != _norm(match.start_date) or _norm(generated.end_date) != _norm(match.end_date):
            if (generated.start_date, generated.end_date) != (match.start_date, match.end_date):
                issues.append(
                    f"Corrected dates for {match.employer or match.title} to match the profile."
                )
        bullets: list[str] = []
        for bullet in generated.bullets:
            if unsupported_metrics(bullet, data):
                issues.append(f"Removed bullet with an unsupported numeric claim: '{bullet[:90]}'")
                continue
            bullets.append(bullet)
        known_experience.append(
            generated.model_copy(
                update={
                    "employer": match.employer,
                    "title": match.title,
                    "start_date": match.start_date,
                    "end_date": match.end_date,
                    "bullets": bullets,
                }
            )
        )

    supported_skills = []
    for skill in content.skills:
        if _supported_skill(skill, data):
            supported_skills.append(skill)
        else:
            issues.append(f"Removed unsupported skill: '{skill}'.")

    education = [
        line
        for line in content.education
        if unsupported_metrics(line, data) == [] and _text_supported(line, data)
    ]
    for line in content.education:
        if line not in education:
            issues.append(f"Removed education line not found in profile: '{line[:90]}'")

    certifications = [
        line
        for line in content.certifications
        if unsupported_metrics(line, data) == [] and _text_supported(line, data)
    ]
    for line in content.certifications:
        if line not in certifications:
            issues.append(f"Removed certification not found in profile: '{line[:90]}'")

    for issue in unsupported_metrics(content.cover_letter, data):
        issues.append(f"Cover letter needs review: {issue}")
    gap_phrases = (
        "not documented in my profile",
        "not part of my stated",
        "not stated in my profile",
        "i have not used",
        "i do not have experience",
        "cannot be verified",
    )
    if any(phrase in content.cover_letter.lower() for phrase in gap_phrases):
        issues.append(
            "Cover letter lists missing requirements; rewrite it to focus on verified strengths."
        )

    answers: list[GeneratedAnswer] = []
    for answer in content.answers:
        if answer.answer and answer.source != "profile":
            answer = answer.model_copy(update={"needs_confirmation": True})
        if answer.answer and unsupported_metrics(answer.answer, data):
            issues.append(
                f"Answer for '{answer.question[:80]}' contains unverified numeric claims; confirm it."
            )
            answer = answer.model_copy(update={"needs_confirmation": True})
        answers.append(answer)

    cleaned = content.model_copy(
        update={
            "experience": known_experience,
            "skills": supported_skills,
            "education": education,
            "certifications": certifications,
            "answers": answers,
        }
    )
    return cleaned, list(dict.fromkeys(issues))


def content_to_text(content: DocumentContent) -> str:
    lines: list[str] = []
    if content.summary:
        lines += ["PROFESSIONAL SUMMARY", content.summary, ""]
    if content.skills:
        lines += ["SKILLS", ", ".join(content.skills), ""]
    if content.experience:
        lines.append("EXPERIENCE")
        for item in content.experience:
            dates = " - ".join(part for part in (item.start_date, item.end_date) if part)
            header = " | ".join(part for part in (item.title, item.employer, dates) if part)
            lines.append(header)
            lines.extend(f"- {bullet}" for bullet in item.bullets)
            lines.append("")
    if content.education:
        lines += ["EDUCATION", *content.education, ""]
    if content.certifications:
        lines += ["CERTIFICATIONS", *content.certifications, ""]
    if content.cover_letter:
        lines += ["COVER LETTER", content.cover_letter, ""]
    if content.answers:
        lines.append("APPLICATION ANSWERS")
        for answer in content.answers:
            lines.append(f"Q: {answer.question}")
            lines.append(f"A: {answer.answer or '[needs your input]'}")
            lines.append("")
    return "\n".join(lines).strip()
