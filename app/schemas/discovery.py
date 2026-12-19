from __future__ import annotations

from pydantic import BaseModel, Field


class SavedSearchCreate(BaseModel):
    name: str
    criteria: dict = Field(default_factory=dict)
    sources: list[str] = Field(default_factory=list)
    enabled: bool = True
    schedule_enabled: bool = False
    interval_hours: int = Field(6, ge=1, le=168)
    jitter_minutes: int = Field(10, ge=0, le=120)


class SavedSearchUpdate(BaseModel):
    name: str | None = None
    criteria: dict | None = None
    sources: list[str] | None = None
    enabled: bool | None = None
    schedule_enabled: bool | None = None
    interval_hours: int | None = Field(None, ge=1, le=168)
    jitter_minutes: int | None = Field(None, ge=0, le=120)


class FromProfileRequest(BaseModel):
    name: str = "Resume-based search"
    sources: list[str] | None = None
    max_results: int = Field(40, ge=5, le=200)
    include_startups: bool = True
    schedule_enabled: bool = False
    interval_hours: int = Field(6, ge=1, le=168)
    jitter_minutes: int = Field(10, ge=0, le=120)


class SavedSearchOut(BaseModel):
    id: int
    name: str
    criteria: dict
    sources: list[str]
    enabled: bool
    schedule_enabled: bool = False
    interval_hours: int = 6
    jitter_minutes: int = 10
    next_run_at: str | None = None
    last_success_at: str | None = None
    consecutive_failures: int = 0
    source_health: dict = Field(default_factory=dict)
    last_run_at: str | None = None
    last_result: dict
    created_at: str | None = None
    updated_at: str | None = None


class CriteriaPreview(BaseModel):
    criteria: dict
    profile_verified: bool
    notes: list[str] = Field(default_factory=list)


class SearchLink(BaseModel):
    name: str
    url: str
    note: str


class BulkUrlImportRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=25)


class BulkUrlImportSummary(BaseModel):
    imported: int
    duplicates: int
    errors: list[str] = Field(default_factory=list)
    job_ids: list[int] = Field(default_factory=list)


class StartupSignalOut(BaseModel):
    id: int
    company: str
    round: str
    amount: str
    announced_date: str | None = None
    source: str
    url: str
    summary: str
    watched: bool
    created_at: str | None = None


class WatchlistCreate(BaseModel):
    company: str
    ats_type: str | None = None
    ats_slug: str | None = None
    domain: str | None = None
    notes: str = ""


class WatchlistOut(BaseModel):
    id: int
    company: str
    domain: str | None = None
    ats_type: str | None = None
    ats_slug: str | None = None
    enabled: bool
    notes: str
    created_at: str | None = None
