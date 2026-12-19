from __future__ import annotations

from pydantic import BaseModel, Field


class GeneratedExperience(BaseModel):
    employer: str = ""
    title: str = ""
    start_date: str = ""
    end_date: str = ""
    bullets: list[str] = Field(default_factory=list)


class GeneratedAnswer(BaseModel):
    question: str = ""
    answer: str = ""
    needs_confirmation: bool = False
    source: str = "profile"


class DocumentContent(BaseModel):
    summary: str = ""
    skills: list[str] = Field(default_factory=list)
    experience: list[GeneratedExperience] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    cover_letter: str = ""
    answers: list[GeneratedAnswer] = Field(default_factory=list)


class GenerateRequest(BaseModel):
    job_id: int
    kinds: list[str] = Field(default_factory=lambda: ["cv", "cover_letter", "answers"])
    tone: str = "professional"
    length: str = "concise"
    regional_spelling: str = "en-US"
    question_limit: int = 8


class DocumentUpdate(BaseModel):
    title: str | None = None
    content: DocumentContent | None = None
    change_summary: str | None = None


class DocumentOut(BaseModel):
    id: int
    job_id: int | None
    kind: str
    title: str
    content: DocumentContent = Field(default_factory=DocumentContent)
    text: str
    status: str
    version: int
    provider_name: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    change_summary: str
    issues: list[str] = Field(default_factory=list)
    has_docx: bool = False
    has_pdf: bool = False
    created_at: str | None = None
