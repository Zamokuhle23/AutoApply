from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404, require_verified_profile
from app.core.errors import NotFoundError, ValidationFailure
from app.db.session import get_db
from app.schemas.document import DocumentUpdate, GenerateRequest
from app.services.activity import log_activity
from app.services.documents.generator import generate_for_job
from app.services.documents.service import (
    approve_document,
    delete_document,
    file_path,
    get_document,
    list_documents,
    serialize_document,
    update_document,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("/generate", status_code=201)
async def generate_documents(payload: GenerateRequest, db: Session = Depends(get_db)) -> dict:
    _, data = require_verified_profile(db)
    job = get_job_or_404(db, payload.job_id)
    if not job.description.strip():
        raise ValidationFailure("Add or import the job description before generating documents.")
    documents = await generate_for_job(
        db,
        job,
        kinds=payload.kinds,
        tone=payload.tone,
        length=payload.length,
        regional_spelling=payload.regional_spelling,
        question_limit=payload.question_limit,
    )
    job.status = "preparing_documents"
    db.commit()
    return {
        "documents": [serialize_document(document) for document in documents],
        "profile_verified": True,
    }


@router.get("")
def list_document_endpoint(
    job_id: int | None = None,
    status: str | None = None,
    kind: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    return [
        serialize_document(document)
        for document in list_documents(db, job_id=job_id, status=status, kind=kind)
    ]


@router.get("/{document_id}")
def get_document_endpoint(document_id: int, db: Session = Depends(get_db)) -> dict:
    return serialize_document(get_document(db, document_id))


@router.patch("/{document_id}")
def update_document_endpoint(
    document_id: int, payload: DocumentUpdate, db: Session = Depends(get_db)
) -> dict:
    document = update_document(db, get_document(db, document_id), payload)
    log_activity(
        db,
        "document_edited",
        f"Document #{document.id} edited; it returned to draft status.",
        meta={"document_id": document.id, "job_id": document.job_id},
    )
    return serialize_document(document)


@router.post("/{document_id}/approve")
def approve_document_endpoint(document_id: int, db: Session = Depends(get_db)) -> dict:
    document = approve_document(db, get_document(db, document_id))
    log_activity(
        db,
        "document_approved",
        f"Approved '{document.title}' (v{document.version}).",
        meta={"document_id": document.id, "job_id": document.job_id},
    )
    return serialize_document(document)


@router.post("/{document_id}/regenerate", status_code=201)
async def regenerate_document(
    document_id: int,
    tone: str = Query("professional"),
    length: str = Query("concise"),
    regional_spelling: str = Query("en-US"),
    db: Session = Depends(get_db),
) -> dict:
    existing = get_document(db, document_id)
    if existing.job_id is None:
        raise ValidationFailure("This document is not linked to a job.")
    _, data = require_verified_profile(db)
    job = get_job_or_404(db, existing.job_id)
    documents = await generate_for_job(
        db,
        job,
        kinds=[existing.kind],
        tone=tone,
        length=length,
        regional_spelling=regional_spelling,
    )
    if not documents:
        raise ValidationFailure("Regeneration produced no document.")
    return serialize_document(documents[0])


@router.get("/{document_id}/download")
def download_document(
    document_id: int, format: str = Query("docx"), db: Session = Depends(get_db)
) -> FileResponse:
    document = get_document(db, document_id)
    fmt = format.lower()
    if fmt not in {"docx", "pdf"}:
        raise ValidationFailure("Format must be docx or pdf.")
    path = file_path(db, document, fmt)
    media = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if fmt == "docx"
        else "application/pdf"
    )
    if not path.exists():
        raise NotFoundError("Exported file not found.")
    return FileResponse(
        path,
        media_type=media,
        filename=f"{document.kind}-v{document.version}.{fmt}",
    )


@router.delete("/{document_id}")
def delete_document_endpoint(
    document_id: int, confirm: str = Query(...), db: Session = Depends(get_db)
) -> dict:
    if confirm != "DELETE":
        raise ValidationFailure('Type "DELETE" to confirm deleting this document.')
    document = get_document(db, document_id)
    delete_document(db, document)
    return {"deleted": True}
