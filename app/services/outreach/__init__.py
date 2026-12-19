"""Outreach package: SMTP sending, contacts and approved-only email drafts."""

from app.services.outreach import contacts, sender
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

__all__ = [
    "approve_draft",
    "contacts",
    "delete_outreach",
    "generate_draft",
    "get_outreach",
    "list_outreach",
    "send_draft",
    "sender",
    "serialize_outreach",
    "update_draft",
]
