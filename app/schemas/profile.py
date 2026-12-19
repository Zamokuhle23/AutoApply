from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExperienceItem(BaseModel):
    employer: str = ""
    title: str = ""
    start_date: str = ""
    end_date: str = ""
    location: str = ""
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    source: str = "user"


class EducationItem(BaseModel):
    institution: str = ""
    degree: str = ""
    field: str = ""
    start_date: str = ""
    end_date: str = ""
    source: str = "user"


class CertificationItem(BaseModel):
    name: str = ""
    issuer: str = ""
    date: str = ""
    source: str = "user"


class SkillItem(BaseModel):
    name: str = ""
    level: str = ""
    evidence: str = ""
    source: str = "user"


class ProjectItem(BaseModel):
    name: str = ""
    description: str = ""
    url: str = ""
    highlights: list[str] = Field(default_factory=list)
    source: str = "user"


class LanguageItem(BaseModel):
    name: str = ""
    level: str = ""
    source: str = "user"


class ApplicationFact(BaseModel):
    key: str = ""
    label: str = ""
    value: str = ""
    source: str = "user"


class WorkPreferences(BaseModel):
    target_titles: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=list)
    work_modes: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    min_salary: float | None = None
    currency: str = ""
    willing_to_relocate: bool | None = None
    notice_period: str = ""


class ProfileData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""
    headline: str = ""
    summary: str = ""
    work_authorization: str = ""
    salary_expectation: str = ""
    cover_letter_context: str = ""
    years_experience: float | None = None
    skills: list[SkillItem] = Field(default_factory=list)
    experience: list[ExperienceItem] = Field(default_factory=list)
    education: list[EducationItem] = Field(default_factory=list)
    certifications: list[CertificationItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    languages: list[LanguageItem] = Field(default_factory=list)
    application_facts: list[ApplicationFact] = Field(default_factory=list)
    preferences: WorkPreferences = Field(default_factory=WorkPreferences)

    @field_validator(
        "skills", "experience", "education", "certifications", "projects", "languages",
        "application_facts", mode="before"
    )
    @classmethod
    def _none_to_list(cls, value):
        return value or []


class ProfileOut(BaseModel):
    data: ProfileData
    verified: bool = False
    imported_from: str | None = None
    completeness: int = 0
    updated_at: str | None = None
    import_note: str | None = None


class ProfileUpdate(BaseModel):
    data: ProfileData
    verified: bool | None = None


class ConfirmFactsRequest(BaseModel):
    verified: bool = True
