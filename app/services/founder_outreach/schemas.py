from __future__ import annotations

from pydantic import BaseModel, Field


class EvidenceInput(BaseModel):
    id: str = ""
    page_id: str = ""
    quote: str = ""
    claim: str = ""
    confidence: float = 0.7


class Fact(BaseModel):
    value: str = ""
    status: str = "unknown"
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    notes: str = ""


class ResearchExtraction(BaseModel):
    evidence: list[EvidenceInput] = Field(default_factory=list)
    description: Fact = Field(default_factory=Fact)
    products: list[Fact] = Field(default_factory=list)
    customers: Fact = Field(default_factory=Fact)
    industries: list[Fact] = Field(default_factory=list)
    business_model: Fact = Field(default_factory=Fact)
    value_proposition: Fact = Field(default_factory=Fact)
    technology_and_ai: list[Fact] = Field(default_factory=list)
    company_stage: Fact = Field(default_factory=Fact)
    funding_context: Fact = Field(default_factory=Fact)
    growth_signals: list[Fact] = Field(default_factory=list)
    challenges: list[Fact] = Field(default_factory=list)
    hiring_signals: list[Fact] = Field(default_factory=list)


class ResearchUpdate(BaseModel):
    description: str | None = None
    products: list[str] | None = None
    customers: str | None = None
    industries: list[str] | None = None
    business_model: str | None = None
    value_proposition: str | None = None
    technologies: list[str] | None = None
    company_stage: str | None = None
    funding_context: str | None = None
    growth_signals: list[str] | None = None
    challenges: list[str] | None = None
    hiring_signals: list[str] | None = None
    review_notes: str | None = None


class BatchResearchRequest(BaseModel):
    startup_ids: list[int] = Field(default_factory=list, max_length=50)
    campaign_id: int | None = None
    force: bool = False


class ApproveResearchRequest(BaseModel):
    notes: str = ""

class OpportunityProfile(BaseModel):
    headline: str = ""
    capabilities: list[str] = Field(default_factory=list)
    positioning: str = ""
    constraints: list[str] = Field(default_factory=list)


class OpportunityProfileUpdate(BaseModel):
    headline: str | None = None
    capabilities: list[str] | None = None
    positioning: str | None = None
    constraints: list[str] | None = None


class OpportunityCandidate(BaseModel):
    title: str = ""
    business_area: str = ""
    observed_context: str = ""
    opportunity: str = ""
    proposed_contribution: str = ""
    expected_outcome: str = ""
    why_skills_relevant: str = ""
    relevant_skills: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    introduction_angle: str = ""
    business_relevance: int = 0
    potential_business_impact: int = 0
    technical_feasibility: int = 0
    confidence: float = 0.0


class OpportunityExtraction(BaseModel):
    opportunities: list[OpportunityCandidate] = Field(default_factory=list)
    no_strong_match: bool = False
    notes: str = ""


class OpportunityUpdate(BaseModel):
    title: str | None = None
    business_area: str | None = None
    observed_context: str | None = None
    opportunity: str | None = None
    proposed_contribution: str | None = None
    expected_outcome: str | None = None
    why_skills_relevant: str | None = None
    introduction_angle: str | None = None
    relevant_skills: list[str] | None = None
    assumptions: list[str] | None = None
    unknowns: list[str] | None = None
    review_notes: str | None = None


class BatchOpportunityRequest(BaseModel):
    startup_ids: list[int] = Field(default_factory=list, max_length=50)
    campaign_id: int | None = None
    force: bool = False


class ApproveOpportunityRequest(BaseModel):
    notes: str = ""


class RejectOpportunityRequest(BaseModel):
    reason: str = ""

class FounderEmailDraft(BaseModel):
    subject: str = ""
    body: str = ""
    personalization_rationale: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class FounderEmailQuality(BaseModel):
    personalization: int = 0
    evidence_grounding: int = 0
    opportunity_relevance: int = 0
    naturalness: int = 0
    clarity: int = 0
    conciseness: int = 0
    professional_tone: int = 0
    credibility: int = 0
    overall: int = 0
    why_this_startup: str = ""
    why_this_founder: str = ""
    business_opportunity: str = ""
    skills_relevance: str = ""
    evidence_support: str = ""
    unsupported_claims: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    verdict: str = ""


class FounderEmailGenerateRequest(BaseModel):
    contact_id: int
    force: bool = False


class BatchEmailGenerateRequest(BaseModel):
    campaign_id: int | None = None
    startup_ids: list[int] = Field(default_factory=list, max_length=100)
    contact_ids: list[int] = Field(default_factory=list, max_length=500)
    force: bool = False


class FounderEmailUpdate(BaseModel):
    subject: str | None = None
    body: str | None = None
    review_notes: str | None = None


class ApproveEmailRequest(BaseModel):
    notes: str = ""


class RejectEmailRequest(BaseModel):
    reason: str = ""


class BulkApproveRequest(BaseModel):
    email_ids: list[int] = Field(default_factory=list, max_length=500)
    confirm: bool = False
    typed_confirmation: str = ""

class ProviderSettingsUpdate(BaseModel):
    provider: str = "smtp"
    sender_name: str = ""
    from_email: str = ""
    reply_to: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    gmail_client_id: str = ""
    gmail_redirect_uri: str = ""
    public_base_url: str = "http://127.0.0.1:8000"
    compliance_text: str = ""
    sender_jurisdiction: str = ""
    password: str | None = None
    client_secret: str | None = None
    refresh_token: str | None = None
    clear_password: bool = False
    clear_gmail_tokens: bool = False


class TestEmailRequest(BaseModel):
    to_email: str
    confirm: bool = False


class CampaignExecutionUpdate(BaseModel):
    auto_send: bool | None = None
    include_company_inboxes: bool | None = None
    include_team_members: bool | None = None
    daily_limit: int | None = None
    min_interval_seconds: int | None = None
    max_interval_seconds: int | None = None
    send_days: list[str] | None = None
    send_window_start: str | None = None
    send_window_end: str | None = None
    timezone: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    max_contacts: int | None = None
    followups_enabled: bool | None = None
    followup_delays: list[int] | None = None
    max_followups: int | None = None


class BulkEmailActionRequest(BaseModel):
    email_ids: list[int] = Field(default_factory=list, max_length=500)

class EmailSendRequest(BaseModel):
    confirm: bool = False
    typed_confirmation: str = ""


class ReconcileRequest(BaseModel):
    delivered: bool
    notes: str = ""


class SuppressionCreate(BaseModel):
    email: str = ""
    domain: str = ""
    reason: str = "manual"
    source: str = "manual"
    notes: str = ""


class MarkReplyRequest(BaseModel):
    message_id: str = ""
    summary: str = ""


class MarkBounceRequest(BaseModel):
    bounce_type: str = "hard"
    reason: str = ""
    message_id: str = ""


class BulkSuppressionRequest(BaseModel):
    entries: list[dict] = Field(default_factory=list, max_length=5000)

class MarkSentManualRequest(BaseModel):
    confirm: bool = False
    typed_confirmation: str = ""

class PrepareCampaignRequest(BaseModel):
    auto_approve_clean: bool = False
    max_startups: int = Field(10, ge=1, le=25)
