from __future__ import annotations

from pydantic import BaseModel, Field


class ApplicationEventOut(BaseModel):
    id: int
    status: str
    note: str
    created_at: str | None = None


class ApplicationOut(BaseModel):
    id: int
    job_id: int
    job_title: str = ""
    company: str = ""
    status: str
    application_url: str
    documents: list[int] = Field(default_factory=list)
    document_labels: list[str] = Field(default_factory=list)
    answers: list[dict] = Field(default_factory=list)
    notes: str
    next_action: str
    applied_at: str | None = None
    submission_confirmed_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    events: list[ApplicationEventOut] = Field(default_factory=list)


class ApplicationCreate(BaseModel):
    job_id: int
    document_ids: list[int] = Field(default_factory=list)
    notes: str = ""


class ApplicationUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None
    next_action: str | None = None
    answers: list[dict] | None = None
    document_ids: list[int] | None = None
    confirmed: bool = False
    note: str = ""


class SubmissionConfirmation(BaseModel):
    confirm: bool = False
    typed_confirmation: str = ""


class DashboardOut(BaseModel):
    counts: dict[str, int]
    recent_activity: list[dict]
    provider_status: dict
    profile_ready: bool
    profile_completeness: int = 0
    top_matches: list[dict]


class LogOut(BaseModel):
    id: int
    level: str
    event: str
    message: str
    meta: dict
    created_at: str | None = None
