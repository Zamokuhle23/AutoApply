from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class JobRequirements(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mandatory_requirements: list[str] = Field(default_factory=list)
    preferred_requirements: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    technical_skills: list[str] = Field(default_factory=list)
    experience_level: str = ""
    min_years_experience: float | None = None
    education_requirements: list[str] = Field(default_factory=list)
    certification_requirements: list[str] = Field(default_factory=list)
    location_requirements: str = ""
    work_authorization_requirements: str = ""
    salary_information: str = ""
    application_questions: list[str] = Field(default_factory=list)
    special_instructions: list[str] = Field(default_factory=list)
    extraction_method: str = "heuristic"


class MatchBreakdown(BaseModel):
    skills: float = 0.0
    experience: float = 0.0
    education: float = 0.0
    location: float = 0.0
    seniority: float = 0.0
    preferred: float = 0.0


class MatchResult(BaseModel):
    score: int = 0
    recommendation: str = "possible_match"
    breakdown: MatchBreakdown = Field(default_factory=MatchBreakdown)
    weights: dict[str, float] = Field(default_factory=dict)
    strong_evidence: list[str] = Field(default_factory=list)
    weak_evidence: list[str] = Field(default_factory=list)
    missing_mandatory: list[str] = Field(default_factory=list)
    unknown_information: list[str] = Field(default_factory=list)
    summary: str = ""
    method: str = "deterministic"
    disclaimer: str = (
        "Estimate based on evidence present in your profile, not a prediction of hiring probability."
    )


class JobCreate(BaseModel):
    title: str = ""
    company: str = ""
    location: str = ""
    work_mode: str = "unknown"
    employment_type: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str = ""
    description: str = ""
    application_url: str = ""
    source: str = "manual"
    source_job_id: str | None = None
    posted_date: str | None = None
    raw: dict = Field(default_factory=dict)


class JobUpdate(BaseModel):
    title: str | None = None
    company: str | None = None
    location: str | None = None
    work_mode: str | None = None
    employment_type: str | None = None
    description: str | None = None
    application_url: str | None = None
    status: str | None = None
    user_notes: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str | None = None


class UrlImportRequest(BaseModel):
    url: str
    title: str = ""
    company: str = ""


class JobOut(BaseModel):
    id: int
    title: str
    company: str
    location: str
    work_mode: str
    employment_type: str
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str
    description: str
    application_url: str
    source: str
    source_job_id: str | None
    posted_date: str | None
    closing_date: str | None
    requirements: JobRequirements = Field(default_factory=JobRequirements)
    fit: MatchResult = Field(default_factory=MatchResult)
    fit_score: int | None = None
    status: str
    user_notes: str
    canonical_url: str | None = None
    listing_url: str = ""
    company_careers_url: str | None = None
    external_apply_url: str | None = None
    application_route: str = "UNKNOWN"
    application_provider: str = ""
    application_route_evidence: str = ""
    route_resolution_status: str = "unresolved"
    redirect_chain: list = Field(default_factory=list)
    route_resolved_at: str | None = None
    global_remote_eligibility: str = "unknown"
    eligibility: dict = Field(default_factory=dict)
    seniority: str = ""
    saved_search_id: int | None = None
    startup: bool = False
    funding_round: str = ""
    funding_date: str | None = None
    company_domain: str | None = None
    first_discovered: str | None = None
    last_checked: str | None = None
    updated_at: str | None = None
    document_count: int = 0
    application_id: int | None = None


class JobListResponse(BaseModel):
    items: list[JobOut]
    total: int


class ImportSummary(BaseModel):
    imported: int
    duplicates: int
    errors: list[str] = Field(default_factory=list)


class ScoringWeights(BaseModel):
    skills: float = 0.40
    experience: float = 0.20
    education: float = 0.10
    location: float = 0.10
    seniority: float = 0.10
    preferred: float = 0.10
