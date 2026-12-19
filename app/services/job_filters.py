from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailure
from app.db.models import AppSetting, Job
from app.services import textutils

KEY = "job_company_exclusions"


def get_excluded_companies(db: Session) -> list[str]:
    row = db.get(AppSetting, KEY)
    values = row.value if row and isinstance(row.value, list) else []
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        company = textutils.normalize_ws(str(value or ""))[:300]
        key = company.lower()
        if company and key not in seen:
            seen.add(key)
            result.append(company)
    return result


def save_excluded_companies(db: Session, companies: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in companies:
        company = textutils.normalize_ws(str(value or ""))[:300]
        key = company.lower()
        if company and key not in seen:
            seen.add(key)
            normalized.append(company)
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=normalized))
    else:
        row.value = normalized
    db.commit()
    return normalized


def add_excluded_company(db: Session, company: str) -> list[str]:
    value = textutils.normalize_ws(str(company or ""))[:300]
    if not value:
        raise ValidationFailure("Choose a company to exclude.")
    display = db.scalar(
        select(Job.company)
        .where(func.lower(Job.company) == value.lower())
        .order_by(Job.id)
        .limit(1)
    ) or value
    current = get_excluded_companies(db)
    if not any(item.lower() == display.lower() for item in current):
        current.append(display)
    return save_excluded_companies(db, current)


def remove_excluded_company(db: Session, company: str) -> list[str]:
    value = textutils.normalize_ws(str(company or "")).lower()
    current = [item for item in get_excluded_companies(db) if item.lower() != value]
    return save_excluded_companies(db, current)
