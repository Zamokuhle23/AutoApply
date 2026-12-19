from __future__ import annotations

from datetime import datetime
from threading import Lock

from sqlalchemy.orm import Session

from app.core.timeutils import iso, utcnow
from app.db.models import AppSetting

KEY = "google_jobs_usage"
FREE_MONTHLY_LIMIT = 250
_LOCK = Lock()


def _month_key(now: datetime | None = None) -> str:
    value = now or utcnow()
    return value.strftime("%Y-%m")


def _reset_on(now: datetime | None = None) -> str:
    value = now or utcnow()
    if value.month == 12:
        year, month = value.year + 1, 1
    else:
        year, month = value.year, value.month + 1
    return f"{year:04d}-{month:02d}-01"


def _normalized(value: dict, now: datetime | None = None) -> dict:
    current = _month_key(now)
    limit = int(value.get("limit") or FREE_MONTHLY_LIMIT)
    if value.get("month") != current:
        return {
            "month": current,
            "used": 0,
            "limit": limit,
            "resets_on": _reset_on(now),
            "last_reserved_at": "",
            "last_success_at": "",
            "last_query": "",
        }
    used = max(0, min(limit, int(value.get("used") or 0)))
    return {
        "month": current,
        "used": used,
        "limit": limit,
        "resets_on": str(value.get("resets_on") or _reset_on(now)),
        "last_reserved_at": str(value.get("last_reserved_at") or ""),
        "last_success_at": str(value.get("last_success_at") or ""),
        "last_query": str(value.get("last_query") or ""),
    }


def get_google_jobs_usage(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    value = row.value if row and isinstance(row.value, dict) else {}
    usage = _normalized(value)
    usage["remaining"] = max(0, usage["limit"] - usage["used"])
    usage["exhausted"] = usage["remaining"] <= 0
    return usage


def _save(db: Session, usage: dict) -> dict:
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=usage))
    else:
        row.value = usage
    db.commit()
    result = dict(usage)
    result["remaining"] = max(0, result["limit"] - result["used"])
    result["exhausted"] = result["remaining"] <= 0
    return result


def reserve_google_jobs_search(db: Session) -> dict | None:
    with _LOCK:
        usage = get_google_jobs_usage(db)
        if usage["exhausted"]:
            return None
        usage["used"] = int(usage["used"]) + 1
        usage["last_reserved_at"] = iso(utcnow())
        return _save(db, usage)


def release_google_jobs_search(db: Session) -> dict:
    with _LOCK:
        usage = get_google_jobs_usage(db)
        usage["used"] = max(0, int(usage["used"]) - 1)
        usage["last_reserved_at"] = iso(utcnow())
        return _save(db, usage)


def record_google_jobs_success(db: Session, query: str) -> dict:
    usage = get_google_jobs_usage(db)
    usage["last_success_at"] = iso(utcnow())
    usage["last_query"] = (query or "")[:500]
    return _save(db, usage)


def google_jobs_status(db: Session, *, has_key: bool, enabled: bool) -> dict:
    usage = get_google_jobs_usage(db)
    if not enabled:
        reason = "Google Jobs is disabled in settings."
    elif not has_key:
        reason = "Google Jobs has no SerpAPI key."
    elif usage["exhausted"]:
        reason = (
            f"Google Jobs free monthly limit reached "
            f"({usage['used']}/{usage['limit']}); resumes {usage['resets_on']}."
        )
    else:
        reason = ""
    return {
        **usage,
        "ready": not reason,
        "reason": reason,
    }
