from __future__ import annotations

from sqlalchemy.orm import Session

from app.ai.prompts import JOB_EXTRACTION_SYSTEM, JOB_EXTRACTION_USER, PROMPT_VERSIONS
from app.ai.router import AIRouter
from app.core.errors import ProviderError
from app.core.security import scan_injection, wrap_untrusted
from app.core.timeutils import utcnow
from app.db.models import Job
from app.schemas.job import JobRequirements
from app.services.activity import log_activity
from app.services.discovery.eligibility import extract_eligibility
from app.services import textutils
from app.services.job_parser.heuristics import heuristic_requirements

MAX_DESCRIPTION = 24000


def _merge(ai: JobRequirements, fallback: JobRequirements) -> JobRequirements:
    def pick(primary: list, secondary: list) -> list:
        return primary if primary else secondary

    skills = sorted(set(ai.technical_skills) | set(fallback.technical_skills))
    return JobRequirements(
        mandatory_requirements=pick(ai.mandatory_requirements, fallback.mandatory_requirements),
        preferred_requirements=pick(ai.preferred_requirements, fallback.preferred_requirements),
        responsibilities=pick(ai.responsibilities, fallback.responsibilities),
        technical_skills=skills,
        experience_level=ai.experience_level or fallback.experience_level,
        min_years_experience=ai.min_years_experience
        if ai.min_years_experience is not None
        else fallback.min_years_experience,
        education_requirements=pick(ai.education_requirements, fallback.education_requirements),
        certification_requirements=pick(
            ai.certification_requirements, fallback.certification_requirements
        ),
        location_requirements=ai.location_requirements or fallback.location_requirements,
        work_authorization_requirements=ai.work_authorization_requirements
        or fallback.work_authorization_requirements,
        salary_information=ai.salary_information or fallback.salary_information,
        application_questions=pick(ai.application_questions, fallback.application_questions),
        special_instructions=pick(ai.special_instructions, fallback.special_instructions),
        extraction_method=ai.extraction_method or "ai",
    )


async def parse_job(db: Session, job: Job, *, use_ai: bool = True) -> tuple[JobRequirements, str | None]:
    """Extract requirements. Always works offline via heuristics; AI is optional."""
    fallback = heuristic_requirements(job.title, job.description)
    error: str | None = None
    if use_ai:
        router = AIRouter(db)
        if router.available("job_extraction"):
            job_content = wrap_untrusted("job_description", job.description, max_chars=MAX_DESCRIPTION)
            messages = [
                {"role": "system", "content": JOB_EXTRACTION_SYSTEM},
                {
                    "role": "user",
                    "content": JOB_EXTRACTION_USER.format(
                        schema=JobRequirements.model_json_schema(),
                        title=job.title,
                        company=job.company,
                        job_content=job_content,
                    ),
                },
            ]
            try:
                result, provider = await router.generate_structured(
                    "job_extraction", messages, JobRequirements
                )
                result.extraction_method = "ai"
                merged = _merge(result, fallback)
                _record(db, job, merged, provider.name, provider.model)
                injections = scan_injection(job.description)
                if injections:
                    log_activity(
                        db,
                        "prompt_injection_detected",
                        "Job description contained instruction-like text; it was treated as data only.",
                        level="warning",
                        meta={"job_id": job.id, "markers": injections[:5]},
                    )
                return merged, None
            except ProviderError as exc:
                error = exc.message
                log_activity(
                    db,
                    "job_extraction_fallback",
                    f"AI extraction failed; heuristic extraction used instead: {exc.message}",
                    level="warning",
                    meta={"job_id": job.id, "error": exc.code},
                )
    _record(db, job, fallback, None, None)
    return fallback, error


def _record(db: Session, job: Job, requirements: JobRequirements, provider: str | None, model: str | None) -> None:
    job.requirements = requirements.model_dump()
    job.seniority = requirements.experience_level or textutils.detect_seniority(job.title)
    eligibility = extract_eligibility(job.description, job.location, job.work_mode)
    job.eligibility = eligibility
    job.global_remote_eligibility = eligibility["status"]
    job.last_checked = utcnow()
    meta = dict(job.raw or {})
    if provider:
        meta["extraction_provider"] = provider
        meta["extraction_model"] = model
    meta["extraction_prompt_version"] = PROMPT_VERSIONS["job_extraction"]
    job.raw = meta
    db.commit()
    db.refresh(job)
