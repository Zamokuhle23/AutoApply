from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.core.errors import AppError, ValidationFailure
from app.core.security import sanitize_filename, validate_upload_content
from app.db.models import CandidateProfile
from app.db.session import get_db
from app.schemas.profile import ConfirmFactsRequest, ProfileOut, ProfileUpdate
from app.services.activity import log_activity
from app.services.profile_service import (
    extract_profile_from_cv,
    extract_text_from_bytes,
    get_profile,
    merge_profiles,
    profile_data,
    save_profile,
    serialize_profile,
)

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("", response_model=ProfileOut)
def read_profile(db: Session = Depends(get_db)) -> dict:
    return serialize_profile(get_profile(db))


@router.put("", response_model=ProfileOut)
def update_profile(payload: ProfileUpdate, db: Session = Depends(get_db)) -> dict:
    row = save_profile(db, payload.data, verified=payload.verified)
    log_activity(
        db,
        "profile_updated",
        "Candidate profile saved"
        + (" and marked verified." if payload.verified else "."),
        meta={"verified": bool(row.verified)},
    )
    return serialize_profile(row)


@router.post("/verify", response_model=ProfileOut)
def verify_profile(payload: ConfirmFactsRequest, db: Session = Depends(get_db)) -> dict:
    row = get_profile(db)
    if not row.data:
        raise ValidationFailure("Add profile details before verifying.")
    row.verified = bool(payload.verified)
    db.commit()
    db.refresh(row)
    log_activity(
        db,
        "profile_verified" if row.verified else "profile_unverified",
        "Candidate confirmed the profile facts are accurate."
        if row.verified
        else "Profile verification removed.",
    )
    return serialize_profile(row)


@router.post("/import", response_model=ProfileOut)
async def import_cv(
    file: UploadFile = File(...),
    use_ai: bool = Query(True),
    save: bool = Query(True),
    merge: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    filename = sanitize_filename(file.filename or "cv.pdf")
    content = await file.read()
    validate_upload_content(filename, content)
    text = extract_text_from_bytes(filename, content)
    if len(text.strip()) < 20:
        raise AppError("No readable text was found in the file. Try a text-based PDF or DOCX.")
    extracted, note = await extract_profile_from_cv(db, text, use_ai=use_ai)
    if not save:
        return {
            "data": extracted.model_dump(),
            "verified": False,
            "imported_from": filename,
            "completeness": 0,
            "updated_at": None,
        }
    row = get_profile(db)
    if merge:
        merged = merge_profiles(profile_data(row), extracted)
        row.data = merged.model_dump()
    else:
        row.data = extracted.model_dump()
    row.verified = False
    row.imported_from = filename
    db.commit()
    db.refresh(row)
    log_activity(
        db,
        "profile_imported",
        f"Imported CV '{filename}'. Extracted data is unverified until you confirm it.",
        meta={"note": note or "", "chars": len(text)},
    )
    result = serialize_profile(row)
    result["import_note"] = note or "Review every field, correct anything wrong, then verify."
    return result


@router.post("/import-about-me", response_model=ProfileOut)
async def import_about_me(
    file: UploadFile = File(...),
    use_ai: bool = Query(True),
    db: Session = Depends(get_db),
) -> dict:
    filename = sanitize_filename(file.filename or "about-me.txt")
    content = await file.read()
    validate_upload_content(filename, content)
    text = extract_text_from_bytes(filename, content)
    if len(text.strip()) < 20:
        raise AppError("No readable text was found in the file.")
    extracted, note = await extract_profile_from_cv(db, text, use_ai=use_ai)
    row = get_profile(db)
    merged = merge_profiles(profile_data(row), extracted)
    previous_context = (row.data or {}).get("cover_letter_context", "")
    new_context = text.strip()[:20000]
    merged.cover_letter_context = (
        f"{previous_context}\n\n{new_context}".strip()[:24000]
        if previous_context and new_context not in previous_context
        else new_context
    )
    row.data = merged.model_dump()
    row.verified = False
    db.commit()
    db.refresh(row)
    log_activity(
        db,
        "about_me_imported",
        f"Imported optional about-me details from '{filename}'. Profile is unverified until reviewed.",
        meta={"chars": len(text), "note": note or ""},
    )
    result = serialize_profile(row)
    result["import_note"] = (
        (note + " " if note else "")
        + "Additional details merged. Review and verify the profile; they will be used for cover letters."
    )
    return result


@router.delete("")
def delete_profile(confirm: str = Query(...), db: Session = Depends(get_db)) -> dict:
    if confirm != "DELETE":
        raise ValidationFailure('Type "DELETE" to confirm profile deletion.')
    db.query(CandidateProfile).delete()
    db.commit()
    return {"deleted": True}
