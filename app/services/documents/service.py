from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, UnsafeOperation, ValidationFailure
from app.core.timeutils import iso, utcnow
from app.db.models import Document
from app.schemas.document import DocumentContent, DocumentUpdate
from app.services.documents.export import export_document
from app.services.documents.grounding import content_to_text, validate_content
from app.services.profile_service import get_profile, profile_data


def serialize_document(document: Document) -> dict:
    try:
        content = DocumentContent.model_validate(document.content or {})
    except Exception:
        content = DocumentContent()
    return {
        "id": document.id,
        "job_id": document.job_id,
        "kind": document.kind,
        "title": document.title,
        "content": content.model_dump(),
        "text": document.text,
        "status": document.status,
        "version": document.version,
        "provider_name": document.provider_name,
        "model": document.model,
        "prompt_version": document.prompt_version,
        "change_summary": document.change_summary,
        "issues": document.issues or [],
        "has_docx": bool(document.file_docx),
        "has_pdf": bool(document.file_pdf),
        "created_at": iso(document.created_at),
    }


def get_document(db: Session, document_id: int) -> Document:
    document = db.get(Document, document_id)
    if document is None:
        raise NotFoundError("Document not found.")
    return document


def list_documents(
    db: Session, *, job_id: int | None = None, status: str | None = None, kind: str | None = None
) -> list[Document]:
    query = select(Document)
    if job_id is not None:
        query = query.where(Document.job_id == job_id)
    if status:
        query = query.where(Document.status == status)
    if kind:
        query = query.where(Document.kind == kind)
    return list(db.scalars(query.order_by(Document.id.desc())).all())


def approve_document(db: Session, document: Document) -> Document:
    content = DocumentContent.model_validate(document.content or {})
    if not document.text.strip():
        raise ValidationFailure("This document is empty and cannot be approved.")
    if document.kind == "answers":
        pending = [a for a in content.answers if a.needs_confirmation or not a.answer.strip()]
        if pending:
            raise ValidationFailure(
                f"{len(pending)} application answer(s) still need your confirmation before approval."
            )
    document.status = "approved"
    document.updated_at = utcnow()
    db.commit()
    db.refresh(document)
    return document


def update_document(db: Session, document: Document, payload: DocumentUpdate) -> Document:
    if payload.title is not None:
        document.title = payload.title[:300]
    if payload.change_summary is not None:
        document.change_summary = payload.change_summary[:2000]
    if payload.content is not None:
        data = profile_data(get_profile(db))
        content, issues = validate_content(payload.content, data)
        document.content = content.model_dump()
        document.text = content_to_text(content)
        document.issues = list(dict.fromkeys(issues))
        document.status = "draft"
        export_document(document, content, data)
    document.updated_at = utcnow()
    db.commit()
    db.refresh(document)
    return document


def file_path(db: Session, document: Document, fmt: str) -> Path:
    settings = get_settings()
    stored = document.file_docx if fmt == "docx" else document.file_pdf
    if not stored:
        content = DocumentContent.model_validate(document.content or {})
        data = profile_data(get_profile(db))
        docx, pdf = export_document(document, content, data)
        db.commit()
        stored = docx if fmt == "docx" else pdf
        if not stored:
            raise ValidationFailure("Export failed; the file could not be generated.")
    path = (settings.data_dir / stored).resolve()
    if settings.data_dir.resolve() not in path.parents or not path.exists():
        raise ValidationFailure("The exported file is missing. Regenerate the document.")
    return path


def delete_document(db: Session, document: Document) -> None:
    if document.status == "approved":
        raise UnsafeOperation(
            "Approved documents cannot be deleted because they may be attached to applications."
        )
    db.delete(document)
    db.commit()
