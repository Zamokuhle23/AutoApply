from __future__ import annotations

from pydantic import BaseModel, Field


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    daily_limit: int = Field(10, ge=1, le=50)
    min_interval_seconds: int = Field(180, ge=60, le=3600)
    max_interval_seconds: int = Field(300, ge=60, le=7200)
    send_window_start: str = "09:00"
    send_window_end: str = "17:00"
    timezone: str = "UTC"
    weekdays_only: bool = True
    include_company_inboxes: bool = False
    include_team_members: bool = False
    min_personalization_score: int = Field(80, ge=0, le=100)
    rules: dict = Field(default_factory=dict)


class CampaignUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    daily_limit: int | None = Field(None, ge=1, le=50)
    min_interval_seconds: int | None = Field(None, ge=60, le=3600)
    max_interval_seconds: int | None = Field(None, ge=60, le=7200)
    send_window_start: str | None = None
    send_window_end: str | None = None
    timezone: str | None = None
    weekdays_only: bool | None = None
    include_company_inboxes: bool | None = None
    include_team_members: bool | None = None
    min_personalization_score: int | None = Field(None, ge=0, le=100)
    rules: dict | None = None


class ContactUpdate(BaseModel):
    name: str | None = None
    founder_names: list[str] | None = None
    contact_type: str | None = None
    linkedin: str | None = None
    country: str | None = None
    timezone: str | None = None
    notes: str | None = None

from app.services.founder_outreach.schemas import (  # noqa: E402,F401
    ApproveEmailRequest,
    BulkSuppressionRequest,
    CampaignExecutionUpdate,
    EmailSendRequest,
    MarkBounceRequest,
    MarkSentManualRequest,
    PrepareCampaignRequest,
    MarkReplyRequest,
    ProviderSettingsUpdate,
    ReconcileRequest,
    SuppressionCreate,
    TestEmailRequest,
    ApproveOpportunityRequest,
    ApproveResearchRequest,
    BatchEmailGenerateRequest,
    BatchOpportunityRequest,
    BatchResearchRequest,
    BulkApproveRequest,
    FounderEmailDraft,
    FounderEmailGenerateRequest,
    FounderEmailQuality,
    FounderEmailUpdate,
    OpportunityProfile,
    OpportunityProfileUpdate,
    OpportunityUpdate,
    RejectEmailRequest,
    RejectOpportunityRequest,
    ResearchUpdate,
)
