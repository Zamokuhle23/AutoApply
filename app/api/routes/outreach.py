from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404, require_verified_profile
from app.core.errors import NotFoundError, ValidationFailure
from app.db.models import Contact
from app.db.session import get_db
from app.schemas.outreach import (
    ContactCreate,
    ContactDiscoverRequest,
    OutreachDraftRequest,
    OutreachSendRequest,
    OutreachUpdate,
    SMTPSettingsUpdate,
)
from app.services.outreach import contacts as contacts_service
from app.services.outreach import sender
from app.services.outreach.service import (
    approve_draft,
    delete_outreach,
    generate_draft,
    get_outreach,
    list_outreach,
    send_draft,
    serialize_outreach,
    update_draft,
)

router = APIRouter(prefix="/api/outreach", tags=["outreach"])


@router.get("/settings")
def read_smtp_settings(db: Session = Depends(get_db)) -> dict:
    return sender.public_settings(db)


@router.put("/settings")
def update_smtp_settings(payload: SMTPSettingsUpdate, db: Session = Depends(get_db)) -> dict:
    sender.save_settings(db, payload)
    return sender.public_settings(db)


@router.post("/settings/test")
def test_smtp_settings(db: Session = Depends(get_db)) -> dict:
    ok, message = sender.test_connection(db)
    return {"ok": ok, "message": message}


@router.get("/contacts")
def list_contacts(
    company: str | None = None,
    job_id: int | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    return [
        contacts_service.serialize_contact(row)
        for row in contacts_service.list_contacts(db, company=company, job_id=job_id)
    ]


@router.post("/contacts", status_code=201)
def create_contact(payload: ContactCreate, db: Session = Depends(get_db)) -> dict:
    if payload.job_id is not None:
        get_job_or_404(db, payload.job_id)
    contact = contacts_service.create_contact(
        db,
        company=payload.company,
        email=payload.email,
        name=payload.name,
        role=payload.role,
        job_id=payload.job_id,
        source=payload.source,
        notes=payload.notes,
    )
    return contacts_service.serialize_contact(contact)


@router.delete("/contacts/{contact_id}")
def remove_contact(contact_id: int, db: Session = Depends(get_db)) -> dict:
    contacts_service.delete_contact(db, contact_id)
    return {"deleted": True}


@router.post("/contacts/discover")
async def discover_contacts(payload: ContactDiscoverRequest, db: Session = Depends(get_db)) -> dict:
    return await contacts_service.discover_public_emails(db, job_id=payload.job_id, url=payload.url)


@router.get("")
def list_drafts(status: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    return [serialize_outreach(db, row) for row in list_outreach(db, status=status)]


@router.post("/drafts", status_code=201)
async def create_draft(payload: OutreachDraftRequest, db: Session = Depends(get_db)) -> dict:
    require_verified_profile(db)
    job = get_job_or_404(db, payload.job_id)
    contact = db.get(Contact, payload.contact_id)
    if contact is None:
        raise NotFoundError("Contact not found.")
    outreach = await generate_draft(
        db, job=job, contact=contact, tone=payload.tone, angle=payload.angle
    )
    return serialize_outreach(db, outreach)


@router.get("/{outreach_id}")
def get_draft(outreach_id: int, db: Session = Depends(get_db)) -> dict:
    return serialize_outreach(db, get_outreach(db, outreach_id))


@router.patch("/{outreach_id}")
def edit_draft(outreach_id: int, payload: OutreachUpdate, db: Session = Depends(get_db)) -> dict:
    outreach = update_draft(
        db,
        get_outreach(db, outreach_id),
        subject=payload.subject,
        body=payload.body,
    )
    return serialize_outreach(db, outreach)


@router.post("/{outreach_id}/approve")
def approve(outreach_id: int, db: Session = Depends(get_db)) -> dict:
    outreach = approve_draft(db, get_outreach(db, outreach_id))
    return serialize_outreach(db, outreach)


@router.post("/{outreach_id}/send")
async def send(outreach_id: int, payload: OutreachSendRequest, db: Session = Depends(get_db)) -> dict:
    outreach = await send_draft(
        db,
        get_outreach(db, outreach_id),
        confirm=payload.confirm,
        typed_confirmation=payload.typed_confirmation,
    )
    return serialize_outreach(db, outreach)


@router.delete("/{outreach_id}")
def remove_draft(outreach_id: int, confirm: str = Query(...), db: Session = Depends(get_db)) -> dict:
    if confirm != "DELETE":
        raise ValidationFailure('Type "DELETE" to confirm deletion.')
    delete_outreach(db, get_outreach(db, outreach_id))
    return {"deleted": True}
