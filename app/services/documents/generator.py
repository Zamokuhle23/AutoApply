from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.prompts import (
    ANSWERS_SYSTEM,
    ANSWERS_USER,
    COVER_LETTER_SYSTEM,
    COVER_LETTER_USER,
    CV_TAILORING_SYSTEM,
    CV_TAILORING_USER,
    PROMPT_VERSIONS,
)
from app.ai.router import AIRouter
from app.core.errors import ProviderError
from app.db.models import Document, Job
from app.schemas.document import DocumentContent, GeneratedAnswer, GeneratedExperience
from app.schemas.profile import ProfileData
from app.services import textutils
from app.services.activity import log_activity
from app.services.documents.export import export_document
from app.services.documents.grounding import content_to_text, unsupported_metrics, validate_content
from app.services.jobs_service import requirements_of
from app.services.profile_service import get_profile, profile_data


class CVOutput(BaseModel):
    summary: str = ""
    skills: list[str] = []
    experience: list[GeneratedExperience] = []
    education: list[str] = []
    certifications: list[str] = []


class AnswersOutput(BaseModel):
    answers: list[GeneratedAnswer] = []


def _profile_json(data: ProfileData) -> str:
    return json.dumps(data.model_dump(), ensure_ascii=False, indent=2)[:20000]


def _job_context(job: Job) -> str:
    reqs = requirements_of(job)
    payload = {
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "work_mode": job.work_mode,
        "employment_type": job.employment_type,
        "requirements": reqs.model_dump(),
        "description_excerpt": (job.description or "")[:4000],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _profile_skill_names(data: ProfileData) -> list[str]:
    return [skill.name for skill in data.skills if skill.name]


def _ranked_skills(job: Job, data: ProfileData) -> list[str]:
    reqs = requirements_of(job)
    targets = set(reqs.technical_skills)
    for requirement in reqs.mandatory_requirements:
        targets.update(textutils.extract_skills(requirement))
    names = _profile_skill_names(data)
    matched = [name for name in names if textutils.compact_key(name) in {textutils.compact_key(t) for t in targets}]
    rest = [name for name in names if name not in matched]
    return (matched + rest)[:20]


def heuristic_cv(job: Job, data: ProfileData) -> DocumentContent:
    skills = _ranked_skills(job, data)
    summary = data.summary.strip() or data.headline.strip()
    if not summary:
        summary = (
            f"{data.full_name or 'Candidate'} targeting the {job.title or 'open'} role"
            + (f" at {job.company}" if job.company else "")
            + "."
        )
    experience: list[GeneratedExperience] = []
    targets = {textutils.compact_key(skill) for skill in skills}
    ordered = sorted(
        data.experience,
        key=lambda item: -sum(
            1
            for word in textutils.keyword_tokens(
                f"{item.title} {item.employer} {' '.join(item.responsibilities)}"
            )
            if textutils.compact_key(word) in targets
        ),
    )
    for item in ordered[:4]:
        bullets = list(dict.fromkeys([*item.achievements, *item.responsibilities]))[:5]
        experience.append(
            GeneratedExperience(
                employer=item.employer,
                title=item.title,
                start_date=item.start_date,
                end_date=item.end_date,
                bullets=bullets,
            )
        )
    return DocumentContent(
        summary=summary,
        skills=skills,
        experience=experience,
        education=[
            " - ".join(part for part in (item.degree, item.field, item.institution, item.end_date) if part)
            for item in data.education
        ],
        certifications=[
            " - ".join(part for part in (item.name, item.issuer, item.date) if part)
            for item in data.certifications
        ],
    )


def heuristic_cover_letter(job: Job, data: ProfileData) -> str:
    name = data.full_name or "The candidate"
    skills = _ranked_skills(job, data)[:5]
    relevant = data.experience[0] if data.experience else None
    opening = f"Dear Hiring Manager,\n\nI am applying for the {job.title or 'role'}" + (
        f" at {job.company}" if job.company else ""
    ) + "."
    if data.headline.strip():
        opening += f" {data.headline.strip()}"
    paragraphs = [opening]
    if skills:
        paragraphs.append(
            "My background includes " + ", ".join(skills) + ". "
            + (data.summary.strip() if data.summary else "")
        )
    if relevant:
        achievements = relevant.achievements or relevant.responsibilities
        detail = achievements[0] if achievements else ""
        paragraphs.append(
            f"Most recently, I worked as {relevant.title} at {relevant.employer}"
            + (f", where {detail.rstrip('.')}." if detail else ".")
        )
    paragraphs.append(
        f"I would welcome the opportunity to discuss how my experience fits this role. "
        f"Thank you for your time.\n\nSincerely,\n{name}"
    )
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph.strip())


def heuristic_answers(job: Job, data: ProfileData, question_limit: int) -> list[GeneratedAnswer]:
    reqs = requirements_of(job)
    answers: list[GeneratedAnswer] = []
    for question in reqs.application_questions[:question_limit]:
        matched_fact = None
        for fact in data.application_facts:
            if not fact.value:
                continue
            fact_text = f"{fact.label} {fact.key}"
            if max(
                textutils.coverage(question, fact_text),
                textutils.coverage(fact_text, question),
            ) >= 0.55:
                matched_fact = fact
                break
        if matched_fact is not None:
            answers.append(
                GeneratedAnswer(
                    question=question,
                    answer=matched_fact.value,
                    needs_confirmation=False,
                    source="profile",
                )
            )
            continue
        matched_skills = [
            skill.name
            for skill in data.skills
            if textutils.compact_key(skill.name) in textutils.normalize_key(question)
            and skill.name
        ]
        if matched_skills:
            answers.append(
                GeneratedAnswer(
                    question=question,
                    answer=(
                        f"Yes. My profile lists experience with {', '.join(matched_skills)}. "
                        "Add a specific example from your work before submitting."
                    ),
                    needs_confirmation=True,
                    source="profile",
                )
            )
        else:
            answers.append(
                GeneratedAnswer(
                    question=question,
                    answer="",
                    needs_confirmation=True,
                    source="unknown",
                )
            )
    return answers


async def _ai_cv(
    db: Session, job: Job, data: ProfileData, prefs: dict
) -> tuple[DocumentContent, str | None, str | None, str | None]:
    router = AIRouter(db)
    if not router.available("cv_tailoring"):
        return heuristic_cv(job, data), None, None, None
    messages = [
        {"role": "system", "content": CV_TAILORING_SYSTEM},
        {
            "role": "user",
            "content": CV_TAILORING_USER.format(
                profile=_profile_json(data),
                about_me=(data.cover_letter_context or "none")[:12000],
                job=_job_context(job),
                tone=prefs["tone"],
                length=prefs["length"],
                spelling=prefs["regional_spelling"],
            ),
        },
    ]
    try:
        output, provider = await router.generate_structured("cv_tailoring", messages, CVOutput)
        content = DocumentContent(
            summary=output.summary,
            skills=output.skills,
            experience=output.experience,
            education=output.education,
            certifications=output.certifications,
        )
        if not content.experience and not content.skills:
            return heuristic_cv(job, data), provider.name, provider.model, None
        return content, provider.name, provider.model, f"Generated by {provider.name} ({provider.model})."
    except ProviderError as exc:
        log_activity(
            db,
            "document_generation_fallback",
            f"CV tailoring AI failed; heuristic draft created: {exc.message}",
            level="warning",
            meta={"job_id": job.id, "error": exc.code},
        )
        return heuristic_cv(job, data), None, None, f"AI unavailable ({exc.message}); heuristic draft created."


async def _ai_cover_letter(
    db: Session, job: Job, data: ProfileData, prefs: dict
) -> tuple[str, str | None, str | None, str | None]:
    router = AIRouter(db)
    if not router.available("cover_letter"):
        return heuristic_cover_letter(job, data), None, None, None
    messages = [
        {"role": "system", "content": COVER_LETTER_SYSTEM},
        {
            "role": "user",
            "content": COVER_LETTER_USER.format(
                profile=_profile_json(data),
                about_me=(data.cover_letter_context or "none")[:12000],
                job=_job_context(job),
                tone=prefs["tone"],
                length=prefs["length"],
                spelling=prefs["regional_spelling"],
            ),
        },
    ]
    try:
        text, provider = await router.generate_text("cover_letter", messages, temperature=0.25)
        return text.strip(), provider.name, provider.model, f"Generated by {provider.name} ({provider.model})."
    except ProviderError as exc:
        log_activity(
            db,
            "document_generation_fallback",
            f"Cover letter AI failed; heuristic draft created: {exc.message}",
            level="warning",
            meta={"job_id": job.id, "error": exc.code},
        )
        return heuristic_cover_letter(job, data), None, None, f"AI unavailable ({exc.message}); heuristic draft created."


async def _ai_answers(
    db: Session, job: Job, data: ProfileData, prefs: dict
) -> tuple[list[GeneratedAnswer], str | None, str | None, str | None]:
    questions = requirements_of(job).application_questions[: prefs["question_limit"]]
    if not questions:
        return [], None, None, None
    router = AIRouter(db)
    if not router.available("application_answers"):
        return heuristic_answers(job, data, prefs["question_limit"]), None, None, None
    messages = [
        {"role": "system", "content": ANSWERS_SYSTEM},
        {
            "role": "user",
            "content": ANSWERS_USER.format(
                profile=_profile_json(data),
                job=_job_context(job),
                questions="\n".join(f"- {question}" for question in questions),
            ),
        },
    ]
    try:
        output, provider = await router.generate_structured("application_answers", messages, AnswersOutput)
        answers = output.answers or []
        for answer in answers:
            if not answer.answer.strip():
                answer.needs_confirmation = True
        return answers[: prefs["question_limit"]], provider.name, provider.model, f"Generated by {provider.name} ({provider.model})."
    except ProviderError as exc:
        log_activity(
            db,
            "document_generation_fallback",
            f"Application answer AI failed; heuristic draft created: {exc.message}",
            level="warning",
            meta={"job_id": job.id, "error": exc.code},
        )
        return (
            heuristic_answers(job, data, prefs["question_limit"]),
            None,
            None,
            f"AI unavailable ({exc.message}); heuristic draft created.",
        )


def _next_version(db: Session, job_id: int, kind: str) -> int:
    current = db.scalar(
        select(func.max(Document.version)).where(Document.job_id == job_id, Document.kind == kind)
    )
    return int(current or 0) + 1


def _save_document(
    db: Session,
    *,
    job: Job,
    kind: str,
    title: str,
    content: DocumentContent,
    data: ProfileData,
    provider_name: str | None,
    model: str | None,
    change_summary: str,
    extra_issues: list[str],
) -> Document:
    content, issues = validate_content(content, data)
    issues = list(dict.fromkeys([*extra_issues, *issues]))
    document = Document(
        job_id=job.id,
        kind=kind,
        title=title,
        content=content.model_dump(),
        text=content_to_text(content),
        status="draft",
        version=_next_version(db, job.id, kind),
        provider_name=provider_name,
        model=model,
        prompt_version=PROMPT_VERSIONS.get(kind, PROMPT_VERSIONS["cv_tailoring"]),
        change_summary=change_summary,
        issues=issues,
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    export_document(document, content, data)
    db.commit()
    db.refresh(document)
    return document


async def generate_for_job(
    db: Session,
    job: Job,
    *,
    kinds: list[str],
    tone: str = "professional",
    length: str = "concise",
    regional_spelling: str = "en-US",
    question_limit: int = 8,
) -> list[Document]:
    profile_row = get_profile(db)
    data = profile_data(profile_row)
    prefs = {
        "tone": tone,
        "length": length,
        "regional_spelling": regional_spelling,
        "question_limit": max(1, min(20, question_limit)),
    }
    requested = [kind for kind in kinds if kind in {"cv", "cover_letter", "answers"}]
    created: list[Document] = []
    job_label = f"{job.title or 'Role'}" + (f" at {job.company}" if job.company else "")

    if "cv" in requested:
        content, provider_name, model, note = await _ai_cv(db, job, data, prefs)
        summary = (
            f"Tailored CV for {job_label}. Reordered {len(content.skills)} skills and "
            f"{len(content.experience)} experience entries using verified profile facts."
        )
        created.append(
            _save_document(
                db,
                job=job,
                kind="cv",
                title=f"CV - {job_label}",
                content=content,
                data=data,
                provider_name=provider_name,
                model=model,
                change_summary=summary,
                extra_issues=[note] if note and note.startswith("AI unavailable") else [],
            )
        )

    if "cover_letter" in requested:
        letter, provider_name, model, note = await _ai_cover_letter(db, job, data, prefs)
        created.append(
            _save_document(
                db,
                job=job,
                kind="cover_letter",
                title=f"Cover letter - {job_label}",
                content=DocumentContent(cover_letter=letter),
                data=data,
                provider_name=provider_name,
                model=model,
                change_summary=f"Wrote a {length} cover letter for {job_label} from verified evidence.",
                extra_issues=[note] if note and note.startswith("AI unavailable") else [],
            )
        )

    if "answers" in requested:
        answers, provider_name, model, note = await _ai_answers(db, job, data, prefs)
        if answers or requirements_of(job).application_questions:
            pending = sum(1 for answer in answers if answer.needs_confirmation or not answer.answer)
            created.append(
                _save_document(
                    db,
                    job=job,
                    kind="answers",
                    title=f"Application answers - {job_label}",
                    content=DocumentContent(answers=answers),
                    data=data,
                    provider_name=provider_name,
                    model=model,
                    change_summary=(
                        f"Drafted {len(answers)} application answers; {pending} need your confirmation."
                    ),
                    extra_issues=[note] if note and note.startswith("AI unavailable") else [],
                )
            )

    log_activity(
        db,
        "documents_generated",
        f"Generated {len(created)} draft document(s) for job #{job.id}.",
        meta={"job_id": job.id, "kinds": requested, "document_ids": [doc.id for doc in created]},
    )
    return created
