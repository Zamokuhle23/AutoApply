from __future__ import annotations

from pydantic import BaseModel, Field


class SMTPSettingsOut(BaseModel):
    host: str = ""
    port: int = 587
    username: str = ""
    from_email: str = ""
    from_name: str = ""
    use_tls: bool = True
    use_ssl: bool = False
    daily_limit: int = 10
    has_password: bool = False
    configured: bool = False


class SMTPSettingsUpdate(BaseModel):
    host: str = ""
    port: int = Field(587, ge=1, le=65535)
    username: str = ""
    from_email: str = ""
    from_name: str = ""
    use_tls: bool = True
    use_ssl: bool = False
    daily_limit: int = Field(10, ge=1, le=50)
    password: str | None = None
    clear_password: bool = False


class SMTPTestResult(BaseModel):
    ok: bool
    message: str


class ContactCreate(BaseModel):
    company: str
    email: str
    name: str = ""
    role: str = "founder"
    job_id: int | None = None
    source: str = "manual"
    notes: str = ""


class ContactOut(BaseModel):
    id: int
    company: str
    name: str
    role: str
    email: str
    job_id: int | None
    source: str
    notes: str
    created_at: str | None = None


class ContactDiscoverRequest(BaseModel):
    job_id: int | None = None
    url: str | None = None


class ContactDiscoverResult(BaseModel):
    emails: list[str]
    notes: list[str] = Field(default_factory=list)


class OutreachDraftRequest(BaseModel):
    job_id: int
    contact_id: int
    tone: str = "professional"
    angle: str = ""


class OutreachUpdate(BaseModel):
    subject: str | None = None
    body: str | None = None


class OutreachOut(BaseModel):
    id: int
    job_id: int | None
    contact_id: int | None
    company: str
    contact_name: str
    contact_email: str
    subject: str
    body: str
    status: str
    provider_name: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    issues: list[str] = Field(default_factory=list)
    approved_at: str | None = None
    sent_at: str | None = None
    message_id: str | None = None
    error: str
    created_at: str | None = None
    job_title: str | None = None


class OutreachSendRequest(BaseModel):
    confirm: bool = False
    typed_confirmation: str = ""
