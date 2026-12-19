from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.timeutils import iso, utcnow
from app.db.models import ActivityLog


def log_activity(
    db: Session,
    event: str,
    message: str,
    *,
    level: str = "info",
    meta: dict | None = None,
) -> ActivityLog:
    entry = ActivityLog(
        event=event,
        message=message[:2000],
        level=level,
        meta=meta or {},
        created_at=utcnow(),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def serialize_activity(entry: ActivityLog) -> dict:
    return {
        "id": entry.id,
        "level": entry.level,
        "event": entry.event,
        "message": entry.message,
        "meta": entry.meta or {},
        "created_at": iso(entry.created_at),
    }
