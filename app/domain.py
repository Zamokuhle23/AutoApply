from __future__ import annotations

JOB_STATUSES = [
    "discovered",
    "analyzed",
    "shortlisted",
    "rejected_by_user",
    "preparing_documents",
    "awaiting_review",
    "ready_to_apply",
    "application_started",
    "submitted",
    "assessment",
    "interview",
    "offer",
    "rejected_by_employer",
    "withdrawn",
    "closed",
]

APPLICATION_STATUSES = [
    "application_started",
    "submitted",
    "assessment",
    "interview",
    "offer",
    "rejected_by_employer",
    "withdrawn",
    "closed",
]

DOCUMENT_KINDS = ["cv", "cover_letter", "answers"]

PROVIDER_KINDS = ["openai_compatible", "opencode_go", "ollama", "anthropic", "demo"]

AI_TASKS = [
    "job_extraction",
    "job_fit",
    "cv_tailoring",
    "cover_letter",
    "application_answers",
    "email_classification",
    "outreach_email",
    "browser_field_mapping",
    "profile_extraction",
]

DEFAULT_SCORING_WEIGHTS = {
    "skills": 0.40,
    "experience": 0.20,
    "education": 0.10,
    "location": 0.10,
    "seniority": 0.10,
    "preferred": 0.10,
}

TERMINAL_JOB_STATUSES = {"rejected_by_user", "rejected_by_employer", "withdrawn", "offer", "closed"}

WORK_MODES = ["remote", "hybrid", "on-site", "unknown"]
