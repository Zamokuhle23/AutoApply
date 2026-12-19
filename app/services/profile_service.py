from __future__ import annotations

import io
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.core.timeutils import iso, utcnow
from app.db.models import CandidateProfile
from app.schemas.profile import (
    CertificationItem,
    EducationItem,
    ExperienceItem,
    LanguageItem,
    ProfileData,
    SkillItem,
)

NAME_RE = re.compile(r"^[A-Z][A-Za-z'.-]+(?:\s+[A-Z][A-Za-z'.-]+){1,3}$")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"(?:(?:\+|00)\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?){2,4}\d{2,4}")
SECTION_HEADERS = {
    "summary": {"summary", "profile", "about", "objective"},
    "experience": {"experience", "employment", "work history", "professional experience"},
    "education": {"education", "academic"},
    "skills": {"skills", "technical skills", "technologies", "core competencies"},
    "certifications": {"certifications", "certificates", "licenses"},
    "projects": {"projects", "selected projects"},
    "languages": {"languages"},
}


def get_profile(db: Session) -> CandidateProfile:
    row = db.scalar(select(CandidateProfile).order_by(CandidateProfile.id))
    if row is None:
        row = CandidateProfile(id=1, data=ProfileData().model_dump(), verified=False)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def profile_data(row: CandidateProfile) -> ProfileData:
    try:
        return ProfileData.model_validate(row.data or {})
    except Exception:
        return ProfileData()


def completeness(data: ProfileData) -> int:
    checks = [
        bool(data.full_name),
        bool(data.email),
        bool(data.phone),
        bool(data.location),
        bool(data.headline or data.summary),
        bool(data.skills),
        bool(data.experience),
        bool(data.education),
        bool(data.linkedin or data.github or data.portfolio),
        bool(data.preferences.target_titles or data.preferences.target_locations),
    ]
    return round(100 * sum(checks) / len(checks))


def serialize_profile(row: CandidateProfile) -> dict:
    data = profile_data(row)
    return {
        "data": data.model_dump(),
        "verified": bool(row.verified),
        "imported_from": row.imported_from,
        "completeness": completeness(data),
        "updated_at": iso(row.updated_at),
    }


def save_profile(db: Session, data: ProfileData, verified: bool | None = None) -> CandidateProfile:
    row = get_profile(db)
    row.data = data.model_dump()
    if verified is not None:
        row.verified = bool(verified)
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    return row


def profile_text(data: ProfileData) -> str:
    """Flattened evidence text used for deterministic matching, never for prompts."""
    parts = [
        data.full_name,
        data.headline,
        data.summary,
        data.location,
        data.work_authorization,
        " ".join(skill.name for skill in data.skills),
        " ".join(
            f"{item.employer} {item.title} {item.start_date} {item.end_date} "
            + " ".join(item.responsibilities)
            + " "
            + " ".join(item.achievements)
            for item in data.experience
        ),
        " ".join(f"{e.institution} {e.degree} {e.field}" for e in data.education),
        " ".join(f"{c.name} {c.issuer}" for c in data.certifications),
        " ".join(f"{p.name} {p.description} {' '.join(p.highlights)}" for p in data.projects),
        " ".join(f"{lang.name} {lang.level}" for lang in data.languages),
    ]
    return "\n".join(part for part in parts if part).strip()


def extract_text_from_bytes(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content))
            return "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        except Exception as exc:  # noqa: BLE001
            raise ValidationFailure("Could not read text from the PDF.") from exc
    if suffix == ".docx":
        try:
            from docx import Document

            document = Document(io.BytesIO(content))
            lines = [p.text for p in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    lines.extend(cell.text for cell in row.cells)
            return "\n".join(line for line in lines if line.strip())
        except Exception as exc:  # noqa: BLE001
            raise ValidationFailure("Could not read text from the DOCX file.") from exc
    if suffix in {".txt", ".csv", ".json", ".md"}:
        return content.decode("utf-8-sig", errors="replace")
    raise ValidationFailure("Unsupported CV file type.")


def heuristic_profile_from_text(text: str) -> ProfileData:
    """Best-effort, clearly unverified extraction. The user must review it."""
    data = ProfileData()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines[:6]:
        if NAME_RE.match(line) and len(line) < 60:
            data.full_name = line
            break
    email = EMAIL_RE.search(text)
    if email:
        data.email = email.group(0)
    for line in lines[:15]:
        if "linkedin.com" in line.lower():
            data.linkedin = re.search(r"https?://\S*linkedin\.com/\S+", line, re.I).group(0) if re.search(
                r"https?://\S*linkedin\.com/\S+", line, re.I
            ) else line
        if "github.com" in line.lower():
            data.github = re.search(r"https?://\S*github\.com/\S+", line, re.I).group(0) if re.search(
                r"https?://\S*github\.com/\S+", line, re.I
            ) else line

    current_section = ""
    buckets: dict[str, list[str]] = {key: [] for key in SECTION_HEADERS}
    for line in lines:
        lowered = line.lower().strip(":").strip()
        matched = next((name for name, headers in SECTION_HEADERS.items() if lowered in headers), None)
        if matched:
            current_section = matched
            continue
        if current_section:
            buckets[current_section].append(line)

    if buckets["summary"]:
        data.summary = " ".join(buckets["summary"])[:2000]
    skills_blob = " ".join(buckets["skills"])
    skill_names: list[str] = []
    for chunk in re.split(r"[,;|•·\u2022\n]", skills_blob):
        name = chunk.strip(" -")
        if 1 < len(name) <= 40:
            skill_names.append(name)
    data.skills = [
        SkillItem(name=name, source="imported_cv") for name in dict.fromkeys(skill_names)
    ][:40]

    for line in buckets["education"]:
        if any(word in line.lower() for word in ("university", "college", "institute", "school")):
            data.education.append(EducationItem(institution=line, source="imported_cv"))
        elif data.education:
            data.education[-1].degree = f"{data.education[-1].degree} {line}".strip()

    for line in buckets["certifications"]:
        data.certifications.append(CertificationItem(name=line, source="imported_cv"))

    for line in buckets["languages"]:
        data.languages.append(LanguageItem(name=line, source="imported_cv"))

    experience_lines = buckets["experience"]
    if experience_lines:
        entry = ExperienceItem(source="imported_cv")
        for line in experience_lines:
            bullet = line.lstrip("-•*· ").strip()
            if not bullet:
                continue
            if len(bullet) < 80 and not bullet.endswith(".") and not entry.title:
                entry.title = bullet
            elif len(bullet) < 80 and not bullet.endswith(".") and not entry.employer:
                entry.employer = bullet
            else:
                entry.responsibilities.append(bullet)
        if entry.employer or entry.title or entry.responsibilities:
            data.experience.append(entry)

    return data


async def extract_profile_from_cv(
    db: Session, text: str, *, use_ai: bool = True
) -> tuple[ProfileData, str | None]:
    """AI-assisted extraction falls back to heuristics; result is always unverified."""
    heuristic = heuristic_profile_from_text(text)
    if not use_ai:
        return heuristic, None
    import json

    from app.ai.prompts import PROFILE_EXTRACTION_SYSTEM, PROFILE_EXTRACTION_USER
    from app.ai.router import AIRouter
    from app.core.errors import ProviderError
    from app.core.security import wrap_untrusted

    router = AIRouter(db)
    if not router.available("profile_extraction"):
        return heuristic, None
    messages = [
        {"role": "system", "content": PROFILE_EXTRACTION_SYSTEM},
        {
            "role": "user",
            "content": PROFILE_EXTRACTION_USER.format(
                schema=json.dumps(ProfileData.model_json_schema()),
                cv_content=wrap_untrusted("cv_text", text, max_chars=20000),
            ),
        },
    ]
    try:
        extracted, provider = await router.generate_structured(
            "profile_extraction", messages, ProfileData
        )
    except ProviderError as exc:
        return heuristic, f"AI extraction failed ({exc.message}); heuristic extraction used."
    for skill in extracted.skills:
        skill.source = skill.source or "imported_cv"
    for item in extracted.experience:
        item.source = item.source or "imported_cv"
    if not extracted.full_name:
        extracted.full_name = heuristic.full_name
    if not extracted.email:
        extracted.email = heuristic.email
    if not extracted.skills:
        extracted.skills = heuristic.skills
    if not extracted.experience:
        extracted.experience = heuristic.experience
    return extracted, f"Extracted with {provider.name} ({provider.model}). Review every field."


def _merge_unique(existing: list, incoming: list, key_func) -> list:
    seen = {key_func(item) for item in existing}
    merged = list(existing)
    for item in incoming:
        key = key_func(item)
        if key and key not in seen:
            seen.add(key)
            merged.append(item)
    return merged


def merge_profiles(existing: ProfileData, incoming: ProfileData) -> ProfileData:
    """Merge an imported about-me/CV without wiping verified facts."""
    data = existing.model_copy(deep=True)
    scalar_fields = [
        "full_name", "email", "phone", "location", "linkedin", "github", "portfolio",
        "headline", "summary", "work_authorization", "salary_expectation",
    ]
    for field in scalar_fields:
        if not getattr(data, field) and getattr(incoming, field):
            setattr(data, field, getattr(incoming, field))
    if data.years_experience is None and incoming.years_experience is not None:
        data.years_experience = incoming.years_experience

    data.skills = _merge_unique(
        data.skills, incoming.skills, lambda item: item.name.strip().lower()
    )
    data.experience = _merge_unique(
        data.experience,
        incoming.experience,
        lambda item: f"{item.employer}|{item.title}".strip("|").lower(),
    )
    data.education = _merge_unique(
        data.education,
        incoming.education,
        lambda item: f"{item.institution}|{item.degree}|{item.field}".strip("|").lower(),
    )
    data.certifications = _merge_unique(
        data.certifications, incoming.certifications, lambda item: item.name.strip().lower()
    )
    data.projects = _merge_unique(
        data.projects, incoming.projects, lambda item: item.name.strip().lower()
    )
    data.languages = _merge_unique(
        data.languages, incoming.languages, lambda item: item.name.strip().lower()
    )
    data.application_facts = _merge_unique(
        data.application_facts,
        incoming.application_facts,
        lambda item: f"{item.key}|{item.label}|{item.value}".strip("|").lower(),
    )

    prefs = data.preferences
    for attr in ("target_titles", "target_locations", "work_modes", "employment_types"):
        merged = list(dict.fromkeys([*getattr(prefs, attr), *getattr(incoming.preferences, attr)]))
        setattr(prefs, attr, merged)
    if prefs.min_salary is None:
        prefs.min_salary = incoming.preferences.min_salary
    if not prefs.currency:
        prefs.currency = incoming.preferences.currency
    if prefs.willing_to_relocate is None:
        prefs.willing_to_relocate = incoming.preferences.willing_to_relocate
    if not prefs.notice_period:
        prefs.notice_period = incoming.preferences.notice_period
    return data
