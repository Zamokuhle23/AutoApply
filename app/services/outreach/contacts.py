from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFoundError, ValidationFailure
from app.core.timeutils import iso
from app.db.models import Contact, Job
from app.services.discovery.sources import fetch_page, validate_http_url

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
MAILTO_RE = re.compile(r"mailto:([^\"'>?\s]+)", re.IGNORECASE)
BLOCKED_EMAIL_PARTS = (
    "noreply", "no-reply", "donotreply", "example.com", "sentry", "wixpress",
    "cloudflare", "wordpress", "privacy", "abuse", "postmaster",
)


def validate_email(email: str) -> str:
    value = (email or "").strip().lower()
    if not EMAIL_RE.fullmatch(value):
        raise ValidationFailure("Enter a valid email address.")
    return value


def create_contact(
    db: Session,
    *,
    company: str,
    email: str,
    name: str = "",
    role: str = "founder",
    job_id: int | None = None,
    source: str = "manual",
    notes: str = "",
) -> Contact:
    company = (company or "").strip()[:300]
    if not company:
        raise ValidationFailure("Company is required.")
    email = validate_email(email)
    if job_id is not None and db.get(Job, job_id) is None:
        raise ValidationFailure("The linked job does not exist.")
    contact = Contact(
        company=company,
        email=email,
        name=(name or "").strip()[:200],
        role=(role or "founder").strip()[:80],
        job_id=job_id,
        source=(source or "manual")[:80],
        notes=(notes or "")[:2000],
    )
    db.add(contact)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ValidationFailure("A contact with that email already exists for this company.") from exc
    db.refresh(contact)
    return contact


def list_contacts(db: Session, *, company: str | None = None, job_id: int | None = None) -> list[Contact]:
    query = select(Contact)
    if company:
        query = query.where(Contact.company == company)
    if job_id:
        query = query.where(Contact.job_id == job_id)
    return list(db.scalars(query.order_by(Contact.id.desc())).all())


def delete_contact(db: Session, contact_id: int) -> None:
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise NotFoundError("Contact not found.")
    db.delete(contact)
    db.commit()


def serialize_contact(contact: Contact) -> dict:
    return {
        "id": contact.id,
        "company": contact.company,
        "name": contact.name,
        "role": contact.role,
        "email": contact.email,
        "job_id": contact.job_id,
        "source": contact.source,
        "notes": contact.notes,
        "created_at": iso(contact.created_at),
    }


async def discover_public_emails(
    db: Session, *, job_id: int | None = None, url: str | None = None
) -> dict:
    target = (url or "").strip()
    notes: list[str] = []
    if not target and job_id:
        job = db.get(Job, job_id)
        if job is None:
            raise NotFoundError("Job not found.")
        target = job.application_url
        notes.append(f"Scanned the application page for {job.company}.")
    if not target:
        raise ValidationFailure("Provide a job or URL to scan.")
    validate_http_url(target)
    page = await fetch_page(target)
    html = page["html"]
    found = set(MAILTO_RE.findall(html))
    found.update(EMAIL_RE.findall(html))
    cleaned = []
    for email in found:
        value = email.lower().strip(".,;")
        if any(part in value for part in BLOCKED_EMAIL_PARTS):
            continue
        if len(value) > 320 or value.endswith((".png", ".jpg", ".svg")):
            continue
        cleaned.append(value)
    if not cleaned:
        notes.append("No public email addresses were found on that one page. Add a contact manually.")
    else:
        notes.append("Public emails found on the page. Verify they are relevant before writing.")
    return {"emails": sorted(set(cleaned))[:20], "notes": notes}
