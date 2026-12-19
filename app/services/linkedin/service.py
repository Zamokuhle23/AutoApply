from __future__ import annotations

import re
from urllib.parse import quote_plus, urlparse

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.errors import AppError, ValidationFailure
from app.core.timeutils import utcnow
from app.db.models import Job
from app.schemas.profile import ProfileData
from app.services import textutils
from app.services.activity import log_activity
from app.services.browser.manager import BrowserSession, manager
from app.services.discovery.eligibility import extract_eligibility
from app.services.exports.csv_export import export_after_batch
from app.services.job_parser import parse_job
from app.services.jobs_service import create_job
from app.services.matching.service import match_job
from app.services.profile_service import get_profile, profile_data

GLOBAL_TERMS = (
    "worldwide",
    "work from anywhere",
    "anywhere in the world",
    "global remote",
    "globally remote",
    "remote worldwide",
    "remote globally",
    "open to candidates worldwide",
    "hire anywhere",
    "any location",
)


def search_url(data: ProfileData, *, keywords: str | None = None) -> str:
    titles = data.preferences.target_titles or [item.title for item in data.experience[:2]]
    query = keywords or " ".join(titles[:2]) or "Python backend AI engineer"
    return (
        "https://www.linkedin.com/jobs/search/?keywords="
        + quote_plus(query)
        + "&location=Worldwide&f_WT=2"
    )


async def open_linkedin_session(data: ProfileData, *, keywords: str | None = None) -> BrowserSession:
    url = search_url(data, keywords=keywords)
    return await manager.start_url(url, headed=True, profile_key="linkedin")


def _global_check(description: str, location: str) -> tuple[bool, str]:
    lowered = f"{location} {description}".lower()
    evidence = next((term for term in GLOBAL_TERMS if term in lowered), "")
    info = extract_eligibility(description, location, "remote")
    if info.get("status") == "worldwide":
        return True, evidence or "Eligibility extraction found explicit worldwide language."
    if evidence and info.get("status") in {"unknown"}:
        return True, evidence
    if info.get("status") in {"country_specific", "regional", "not_remote"}:
        return False, f"Eligibility is {info['status']}, not worldwide."
    return False, "No explicit worldwide/global/anywhere remote statement found."


def preview_from_html(html: str, url: str) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()

    title = ""
    for selector in (
        "h1.top-card-layout__title",
        "h1.job-details-jobs-unified-top-card__job-title",
        "h1",
    ):
        node = soup.select_one(selector)
        if node and node.get_text(strip=True):
            title = textutils.normalize_ws(node.get_text(" ", strip=True))
            break
    company = ""
    for selector in (
        "a.topcard__org-name-link",
        "a.job-details-jobs-unified-top-card__company-name",
        ".job-details-jobs-unified-top-card__company-name",
        ".topcard__org-name-link",
    ):
        node = soup.select_one(selector)
        if node and node.get_text(strip=True):
            company = textutils.normalize_ws(node.get_text(" ", strip=True))
            break
    location = ""
    for selector in (
        ".topcard__flavor--bullet",
        ".job-details-jobs-unified-top-card__primary-description-container",
        ".jobs-unified-top-card__bullet",
    ):
        node = soup.select_one(selector)
        if node and node.get_text(strip=True):
            location = textutils.normalize_ws(node.get_text(" ", strip=True))[:300]
            break
    description = ""
    for selector in (
        "div.jobs-description-content__text",
        "div.description__text",
        "section.show-more-less-html",
        "div#job-details",
        "article",
    ):
        node = soup.select_one(selector)
        if node and len(node.get_text(strip=True)) > 100:
            description = textutils.normalize_ws(node.get_text("\n", strip=True))[:40000]
            break
    if not description:
        description = textutils.normalize_ws(soup.get_text("\n", strip=True))[:40000]

    external_apply = ""
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        if href.startswith(("mailto:", "javascript:", "#")):
            continue
        text = textutils.normalize_ws(anchor.get_text(" ", strip=True)).lower()
        host = (urlparse(href).hostname or "").lower()
        if not host or "linkedin.com" in host:
            continue
        if "apply" in text or "apply" in href.lower():
            external_apply = href
            break
    if not external_apply:
        for anchor in soup.find_all("a", href=True):
            href = str(anchor["href"])
            host = (urlparse(href).hostname or "").lower()
            if host and "linkedin.com" not in host and href.startswith(("http://", "https://")):
                external_apply = href
                break

    match = re.search(r"/jobs/view/(\d+)", url or "")
    linkedin_job_id = match.group(1) if match else ""
    global_ok, global_reason = _global_check(description, location)
    return {
        "title": title[:300],
        "company": company[:300],
        "location": location,
        "description": description,
        "url": url,
        "linkedin_job_id": linkedin_job_id,
        "external_apply_url": external_apply[:2000],
        "easy_apply": "easy apply" in (html or "").lower(),
        "global_ok": global_ok,
        "global_reason": global_reason,
        "work_mode": textutils.detect_work_mode(description[:4000], location),
    }


async def capture_current(session: BrowserSession) -> dict:
    if session.page is None:
        raise AppError("The LinkedIn browser session is not open.")
    url = session.page.url
    if "/jobs/view/" not in url:
        raise ValidationFailure(
            "Open a specific LinkedIn job page in the browser, then click Capture. "
            "The app does not scrape search-result pages."
        )
    html = await session.page.content()
    preview = preview_from_html(html, url)
    if not preview["title"]:
        raise ValidationFailure(
            "Could not read the job title. Log in to LinkedIn, open the job, and try again."
        )
    preview["logged_in_hint"] = "Sign in manually if LinkedIn shows a login wall."
    return preview


async def import_captured(db: Session, session: BrowserSession) -> dict:
    preview = await capture_current(session)
    if not preview["global_ok"]:
        raise ValidationFailure(
            "This LinkedIn job does not explicitly state worldwide/global/anywhere remote. "
            f"{preview['global_reason']}"
        )
    job, created = create_job(
        db,
        {
            "title": preview["title"],
            "company": preview["company"],
            "location": preview["location"],
            "work_mode": preview["work_mode"],
            "description": preview["description"],
            "application_url": preview["url"],
            "source": "linkedin",
            "source_job_id": preview["linkedin_job_id"] or preview["url"],
            "raw": {
                "linkedin_url": preview["url"],
                "easy_apply": preview["easy_apply"],
                "global_reason": preview["global_reason"],
                "captured_at": utcnow().isoformat(),
            },
        },
    )
    if created:
        external = preview.get("external_apply_url")
        if external:
            job.external_apply_url = external
            job.application_url = external
            job.application_route = "APPLY_EXTERNALLY"
            job.application_provider = (
                urlparse(external).hostname.replace("www.", "") if urlparse(external).hostname else ""
            )
            job.application_route_evidence = "External apply link captured from the LinkedIn job page."
            job.route_resolution_status = "resolved"
        else:
            job.application_route = "UNKNOWN"
            job.application_route_evidence = (
                "Captured from LinkedIn; no external apply URL found. Use the listing to apply."
            )
            job.route_resolution_status = "needs_review"
        job.route_resolved_at = utcnow()
        job.listing_url = preview["url"]
        db.commit()
        await parse_job(db, job, use_ai=False)
        profile = get_profile(db)
        if profile.verified:
            await match_job(db, job, profile_data(profile), use_ai=False)
        export_after_batch(db)
        log_activity(
            db,
            "linkedin_job_imported",
            f"Imported LinkedIn job '{job.title}' at {job.company}.",
            meta={"job_id": job.id, "url": preview["url"], "external_apply": bool(external)},
        )
    return {
        "job_id": job.id,
        "created": created,
        "title": job.title,
        "company": job.company,
        "external_apply_url": job.external_apply_url,
        "application_route": job.application_route,
        "global_reason": preview["global_reason"],
        "easy_apply": preview["easy_apply"],
    }
