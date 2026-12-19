from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.timeutils import utcnow
from app.db.models import CompanyWatchlist, FundingSignal, Job
from app.services import textutils
from app.services.activity import log_activity
from app.services.discovery.search_sources import (
    ATS_FETCHERS,
    make_client,
    resolve_ats,
)
from app.services.discovery.sources import html_to_text
from app.services.discovery.throttle import throttle
from app.services.job_parser import parse_job
from app.services.exports.csv_export import export_after_batch
from app.services.jobs_service import create_job
from app.services.matching.service import match_job
from app.services.profile_service import get_profile, profile_data

log = get_logger(__name__)

VERB_RE = r"(?:raises|raised|secures|secured|lands|landed|closes|closed|bags|bagged|nabs|netted|gets|got|scores)"
AMOUNT_RE = re.compile(r"([$€£])\s?(\d+(?:[.,]\d+)?)\s?(million|billion|m|b|k)?", re.IGNORECASE)
ROUNDS = [
    "pre-seed", "preseed", "pre-series a", "seed", "series a", "series b", "series c",
    "series d", "series e", "series f", "bridge", "growth", "venture", "debt", "ipo",
]
COMPANY_PREFIXES = re.compile(r"^(exclusive|report|breaking|update|startup)\s*[:\-]\s*", re.I)


def _clean_company(company: str) -> str:
    value = COMPANY_PREFIXES.sub("", company or "").strip(" .,-:–—")
    value = re.sub(r"\s+(raises|raised|secures|secured|lands|landed|closes|closed|bags|nabs).*$", "", value, flags=re.I)
    return textutils.normalize_ws(value)[:255]


def parse_funding_title(title: str, summary: str = "") -> dict | None:
    text = textutils.normalize_ws(f"{title} {summary}")
    if not re.search(VERB_RE, text, re.I):
        return None
    amount_match = AMOUNT_RE.search(text)
    if not amount_match:
        return None
    company = ""
    leading = re.match(rf"^(?P<company>.{{2,90}}?)\s+{VERB_RE}\s+", text, re.I)
    if leading:
        company = leading.group("company")
    if not company:
        anywhere = re.search(rf"(?P<company>[A-Z][\w&.\- ]{{1,80}}?)\s+{VERB_RE}\s+", text)
        if anywhere:
            company = anywhere.group("company")
    company = _clean_company(company)
    if not company or len(company) < 2:
        return None
    amount = f"{amount_match.group(1)}{amount_match.group(2)}"
    suffix = (amount_match.group(3) or "").lower()
    if suffix:
        amount += "M" if suffix.startswith("m") else "B" if suffix.startswith("b") else "K"
    lowered = text.lower()
    round_name = next((name for name in ROUNDS if re.search(rf"\b{re.escape(name)}\b", lowered)), "")
    if not round_name:
        round_name = "funding"
    return {
        "company": company,
        "round": round_name,
        "amount": amount,
        "summary": text[:800],
    }


def _parse_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError):
        return value[:10] or None


def _rss_items(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    for item in root.iter("item"):
        items.append(
            {
                "title": (item.findtext("title") or "").strip(),
                "link": (item.findtext("link") or "").strip(),
                "description": html_to_text(html.unescape(item.findtext("description") or "")),
                "date": _parse_date(item.findtext("pubDate")),
                "source": "techcrunch",
            }
        )
    return items


async def _fetch_techcrunch(client: httpx.AsyncClient, errors: list[str]) -> list[dict]:
    try:
        await throttle.wait("https://techcrunch.com/category/venture/feed/")
        response = await client.get("https://techcrunch.com/category/venture/feed/")
        if response.status_code >= 400:
            errors.append(f"TechCrunch feed returned HTTP {response.status_code}.")
            return []
        return _rss_items(response.text)
    except (httpx.HTTPError, ET.ParseError) as exc:
        errors.append(f"TechCrunch feed unavailable: {str(exc)[:120]}")
        return []


async def _fetch_hn(client: httpx.AsyncClient, errors: list[str], cutoff: int) -> list[dict]:
    stories: list[dict] = []
    for query in ("raises seed", "raises Series A", "raises funding"):
        try:
            await throttle.wait("https://hn.algolia.com/api/v1/search_by_date")
            response = await client.get(
                "https://hn.algolia.com/api/v1/search_by_date",
                params={
                    "query": query,
                    "tags": "story",
                    "numericFilters": f"created_at_i>{cutoff}",
                    "hitsPerPage": 40,
                },
            )
            if response.status_code >= 400:
                errors.append(f"Hacker News search returned HTTP {response.status_code}.")
                continue
            for hit in response.json().get("hits", []):
                title = hit.get("title") or ""
                if not title:
                    continue
                stories.append(
                    {
                        "title": title,
                        "link": hit.get("url")
                        or f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
                        "description": title,
                        "date": _parse_date(hit.get("created_at")),
                        "source": "hackernews",
                    }
                )
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"Hacker News search unavailable: {str(exc)[:120]}")
    return stories


async def refresh_funding(
    db: Session, *, days: int = 30, client: httpx.AsyncClient | None = None
) -> dict:
    owns_client = client is None
    http = client or make_client()
    throttle.reset_budget()
    errors: list[str] = []
    cutoff = int((utcnow() - timedelta(days=max(1, min(365, days)))).timestamp())
    try:
        items = await _fetch_techcrunch(http, errors) + await _fetch_hn(http, errors, cutoff)
        source_map = {}
        for item in items:
            parsed = parse_funding_title(item["title"], item.get("description", ""))
            if not parsed:
                continue
            url = item.get("link", "")
            if not url:
                continue
            parsed["url"] = url
            parsed["source"] = item.get("source", "techcrunch")
            parsed["announced_date"] = item.get("date")
            parsed["raw"] = item
            source_map[(parsed["source"], url)] = parsed
        new_count = 0
        for (source, url), parsed in source_map.items():
            existing = db.scalar(
                select(FundingSignal).where(FundingSignal.source == source, FundingSignal.url == url)
            )
            if existing:
                continue
            db.add(
                FundingSignal(
                    company=parsed["company"],
                    round=parsed["round"],
                    amount=parsed["amount"],
                    announced_date=parsed.get("announced_date"),
                    source=source,
                    url=url,
                    summary=parsed["summary"],
                    raw=parsed.get("raw") or {},
                )
            )
            new_count += 1
        db.commit()
        if new_count:
            log_activity(
                db,
                "funding_signals_refreshed",
                f"Found {new_count} new funding signal(s).",
                meta={"new": new_count, "days": days},
            )
        return {
            "found": len(source_map),
            "new": new_count,
            "errors": list(dict.fromkeys(errors))[:8],
        }
    finally:
        if owns_client:
            await http.aclose()


def find_funding_signal(db: Session, company: str) -> FundingSignal | None:
    key = textutils.compact_key(company)
    if not key:
        return None
    rows = db.scalars(
        select(FundingSignal).order_by(FundingSignal.id.desc()).limit(200)
    ).all()
    for row in rows:
        other = textutils.compact_key(row.company)
        if not other:
            continue
        if other == key:
            return row
        if len(other) >= 4 and (other in key or key in other):
            return row
    return None


def tag_job_from_funding(db: Session, job: Job) -> FundingSignal | None:
    signal = find_funding_signal(db, job.company)
    if signal is None:
        return None
    job.startup = True
    job.funding_round = signal.round
    job.funding_date = signal.announced_date
    return signal


def watchlist_row(db: Session, company: str) -> CompanyWatchlist | None:
    key = textutils.compact_key(company)
    for row in db.scalars(select(CompanyWatchlist)).all():
        if textutils.compact_key(row.company) == key:
            return row
    return None


def add_to_watchlist(
    db: Session,
    company: str,
    *,
    ats_type: str | None = None,
    ats_slug: str | None = None,
    domain: str | None = None,
    notes: str = "",
) -> CompanyWatchlist:
    existing = watchlist_row(db, company)
    if existing:
        existing.ats_type = ats_type or existing.ats_type
        existing.ats_slug = ats_slug or existing.ats_slug
        existing.domain = domain or existing.domain
        existing.enabled = True
        db.commit()
        db.refresh(existing)
        return existing
    row = CompanyWatchlist(
        company=company[:255],
        ats_type=ats_type,
        ats_slug=ats_slug,
        domain=domain,
        notes=notes,
        enabled=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


async def watch_and_import(
    db: Session, signal: FundingSignal, *, client: httpx.AsyncClient | None = None
) -> dict:
    owns_client = client is None
    http = client or make_client()
    try:
        row = add_to_watchlist(db, signal.company, notes=f"Funding radar: {signal.round} {signal.amount}")
        if not row.ats_type or not row.ats_slug:
            resolved = await resolve_ats(http, signal.company)
            if resolved is None:
                signal.watched = True
                db.commit()
                log_activity(
                    db,
                    "startup_ats_not_found",
                    f"Could not find a public ATS board for '{signal.company}'. Add the ATS slug manually.",
                    level="warning",
                    meta={"company": signal.company, "funding_id": signal.id},
                )
                return {
                    "company": signal.company,
                    "ats_type": None,
                    "ats_slug": None,
                    "imported": 0,
                    "duplicates": 0,
                    "error": "No public Greenhouse/Lever/Ashby board found. Add the slug manually.",
                }
            row.ats_type, row.ats_slug = resolved
            db.commit()

        fetcher = ATS_FETCHERS.get(row.ats_type)
        if fetcher is None:
            raise AppError("Unsupported ATS type on the watchlist entry.")
        jobs = await fetcher(http, signal.company, row.ats_slug)
        imported = 0
        duplicates = 0
        profile_row = get_profile(db)
        verified = bool(profile_row.verified)
        for item in jobs:
            job, created = create_job(db, item)
            if not created:
                duplicates += 1
                continue
            imported += 1
            job.saved_search_id = None
            job.startup = True
            job.funding_round = signal.round
            job.funding_date = signal.announced_date
            db.commit()
            await parse_job(db, job, use_ai=False)
            if verified:
                await match_job(db, job, profile_data(profile_row), use_ai=False)
        signal.watched = True
        db.commit()
        export_after_batch(db)
        log_activity(
            db,
            "startup_jobs_imported",
            f"Imported {imported} job(s) from {signal.company} ({row.ats_type}:{row.ats_slug}).",
            meta={
                "company": signal.company,
                "imported": imported,
                "duplicates": duplicates,
                "funding_id": signal.id,
            },
        )
        return {
            "company": signal.company,
            "ats_type": row.ats_type,
            "ats_slug": row.ats_slug,
            "imported": imported,
            "duplicates": duplicates,
            "error": None,
        }
    except (AppError, httpx.HTTPError) as exc:
        return {
            "company": signal.company,
            "ats_type": row.ats_type if "row" in locals() else None,
            "ats_slug": row.ats_slug if "row" in locals() else None,
            "imported": 0,
            "duplicates": 0,
            "error": str(exc)[:250],
        }
    finally:
        if owns_client:
            await http.aclose()


def serialize_signal(signal: FundingSignal) -> dict:
    return {
        "id": signal.id,
        "company": signal.company,
        "round": signal.round,
        "amount": signal.amount,
        "announced_date": signal.announced_date,
        "source": signal.source,
        "url": signal.url,
        "summary": signal.summary,
        "watched": bool(signal.watched),
        "created_at": signal.created_at.isoformat() if signal.created_at else None,
    }


def serialize_watchlist(row: CompanyWatchlist) -> dict:
    return {
        "id": row.id,
        "company": row.company,
        "domain": row.domain,
        "ats_type": row.ats_type,
        "ats_slug": row.ats_slug,
        "enabled": bool(row.enabled),
        "notes": row.notes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def recent_signals(db: Session, *, days: int = 45, round_filter: str = "") -> list[FundingSignal]:
    cutoff = (utcnow() - timedelta(days=max(1, days))).date().isoformat()
    rows = db.scalars(select(FundingSignal).order_by(FundingSignal.id.desc()).limit(400)).all()
    result = []
    for row in rows:
        if round_filter and round_filter.lower() not in row.round.lower():
            continue
        if row.announced_date and row.announced_date[:10] < cutoff:
            continue
        result.append(row)
    return result
