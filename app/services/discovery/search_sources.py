from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from app.core.errors import AppError, ProviderUnavailableError
from app.services import textutils
from app.services.discovery.sources import html_to_text
from app.services.discovery.throttle import parse_retry_after, throttle

SOURCE_META = {
    "remotive": {"label": "Remotive API", "kind": "public_api", "note": "Remote-first public job API."},
    "remoteok": {"label": "Remote OK API", "kind": "public_api", "note": "Public remote job feed."},
    "arbeitnow": {"label": "Arbeitnow API", "kind": "public_api", "note": "EU-heavy public job board API."},
    "weworkremotely": {"label": "We Work Remotely RSS", "kind": "public_feed", "note": "Public RSS feed."},
    "himalayas": {"label": "Himalayas API", "kind": "public_api", "note": "Global remote job board with worldwide filters."},
    "jobicy": {"label": "Jobicy API", "kind": "public_api", "note": "Remote job API with geographic metadata."},
    "watchlist": {
        "label": "Startup watchlist (ATS)",
        "kind": "ats",
        "note": "Greenhouse, Lever, Ashby, Workable and Recruitee public board APIs for companies you watch.",
    },
    "google_jobs": {
        "label": "Google Jobs (via SerpAPI)",
        "kind": "search_api",
        "note": "Free plan: 250 searches/month, then pauses until next month. Requires a SerpAPI key; no Google page scraping.",
    },
    "career_pages": {
        "label": "Public company career pages",
        "kind": "public_web",
        "note": "Watchlist company career pages with JSON-LD JobPosting data.",
    },
}
ATS_TYPES = ["greenhouse", "lever", "ashby", "workable", "recruitee"]
USER_AGENT = "AutoApply/0.1 (local job-search assistant)"


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=25,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json,text/html,application/xml"},
    )


async def _get(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
    await throttle.wait(url)
    try:
        response = await client.get(url, **kwargs)
    except httpx.HTTPError as exc:
        raise ProviderUnavailableError(f"Source request failed: {str(exc)[:150]}") from exc
    if response.status_code in (429, 503):
        retry_after = parse_retry_after(response.headers)
        if retry_after:
            throttle.note_retry_after(url, retry_after)
        raise AppError(
            f"Source rate-limited or temporarily unavailable (HTTP {response.status_code}). "
            "Backing off politely."
        )
    if response.status_code >= 400:
        raise AppError(f"Source returned HTTP {response.status_code}: {url}")
    return response


def _salary_from(text: str) -> tuple[float | None, float | None, str]:
    return textutils.parse_salary(text or "")


def _item(
    *,
    title: str,
    company: str,
    description: str,
    url: str,
    source: str,
    source_job_id: str,
    location: str = "",
    work_mode: str | None = None,
    employment_type: str = "",
    posted_date: str | None = None,
    tags: list[str] | None = None,
    raw: dict | None = None,
) -> dict:
    description = (description or "").strip()
    if isinstance(employment_type, (list, tuple)):
        employment_type = ", ".join(str(value) for value in employment_type if value)
    salary_min, salary_max, currency = _salary_from(description[:9000])
    return {
        "title": textutils.normalize_ws(title)[:300],
        "company": textutils.normalize_ws(company)[:300],
        "location": textutils.normalize_ws(location)[:300],
        "work_mode": work_mode or textutils.detect_work_mode(description[:4000], location),
        "employment_type": (employment_type or "")[:60],
        "salary_min": salary_min,
        "salary_max": salary_max,
        "currency": currency,
        "description": description[:40000],
        "application_url": url,
        "source": source,
        "source_job_id": str(source_job_id)[:255],
        "posted_date": (posted_date or "")[:40] or None,
        "raw": {**(raw or {}), "tags": tags or []},
    }


async def fetch_remotive(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    query = (criteria.get("titles") or criteria.get("skills") or ["Backend Engineer"])[0]
    response = await _get(
        client,
        "https://remotive.com/api/remote-jobs",
        params={"search": query, "limit": 100},
    )
    payload = response.json()
    if not payload.get("jobs"):
        response = await _get(
            client, "https://remotive.com/api/remote-jobs", params={"category": "software-dev", "limit": 100}
        )
        payload = response.json()
    jobs = []
    for row in payload.get("jobs", [])[:120]:
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("company_name", ""),
                description=html_to_text(row.get("description", "")),
                url=row.get("url", ""),
                source="remotive",
                source_job_id=row.get("id", ""),
                location=row.get("candidate_required_location", ""),
                work_mode="remote",
                employment_type=row.get("job_type", ""),
                posted_date=row.get("publication_date"),
                tags=row.get("tags") or [],
                raw={"category": row.get("category"), "salary": row.get("salary")},
            )
        )
    return jobs


async def fetch_remoteok(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    response = await _get(client, "https://remoteok.com/api")
    payload = response.json()
    jobs = []
    if not isinstance(payload, list):
        return jobs
    for row in payload:
        if not isinstance(row, dict) or not row.get("id") or not row.get("title"):
            continue
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("company", ""),
                description=html_to_text(row.get("description", "")),
                url=row.get("url") or row.get("apply_url") or "",
                source="remoteok",
                source_job_id=row.get("id", ""),
                location=row.get("location", "") or "Remote",
                work_mode="remote",
                employment_type=row.get("job_type", ""),
                posted_date=row.get("date"),
                tags=row.get("tags") or [],
                raw={"slug": row.get("slug")},
            )
        )
        if len(jobs) >= 400:
            break
    return jobs


async def fetch_arbeitnow(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    response = await _get(client, "https://www.arbeitnow.com/api/job-board-api")
    payload = response.json()
    jobs = []
    for row in payload.get("data", [])[:120]:
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("company_name", ""),
                description=html_to_text(row.get("description", "")),
                url=row.get("url", ""),
                source="arbeitnow",
                source_job_id=row.get("slug", ""),
                location=row.get("location", ""),
                work_mode="remote" if row.get("remote") else None,
                employment_type=", ".join(row.get("job_types") or []),
                posted_date=str(row.get("created_at", "")) or None,
                tags=row.get("tags") or [],
                raw={"remote": row.get("remote")},
            )
        )
    return jobs


def _rss_items(xml_text: str) -> list[dict]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise AppError("The RSS feed could not be parsed.") from exc
    items = []
    for item in root.iter("item"):
        items.append(
            {
                "title": (item.findtext("title") or "").strip(),
                "link": (item.findtext("link") or "").strip(),
                "description": item.findtext("description") or "",
                "pubDate": item.findtext("pubDate") or "",
                "region": item.findtext("region") or "",
            }
        )
    return items


async def fetch_weworkremotely(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    response = await _get(
        client, "https://weworkremotely.com/categories/remote-programming-jobs.rss"
    )
    jobs = []
    for item in _rss_items(response.text)[:100]:
        title = item["title"]
        company = ""
        if ":" in title:
            company, title = [part.strip() for part in title.split(":", 1)]
        description = html_to_text(html.unescape(item["description"]))
        jobs.append(
            _item(
                title=title,
                company=company,
                description=description,
                url=item["link"],
                source="weworkremotely",
                source_job_id=item["link"],
                location=item.get("region", "") or "Remote",
                work_mode="remote",
                posted_date=item.get("pubDate"),
            )
        )
    return jobs


async def fetch_greenhouse(client: httpx.AsyncClient, company: str, slug: str) -> list[dict]:
    response = await _get(
        client, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    )
    payload = response.json()
    jobs = []
    for row in payload.get("jobs", [])[:500]:
        location = (row.get("location") or {}).get("name", "")
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=company,
                description=html_to_text(html.unescape(row.get("content", ""))),
                url=row.get("absolute_url", ""),
                source=f"greenhouse:{slug}",
                source_job_id=row.get("id", ""),
                location=location,
                posted_date=row.get("updated_at"),
            )
        )
    return jobs


async def fetch_lever(client: httpx.AsyncClient, company: str, slug: str) -> list[dict]:
    response = await _get(client, f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    payload = response.json()
    jobs = []
    rows = payload if isinstance(payload, list) else []
    for row in rows[:500]:
        categories = row.get("categories") or {}
        jobs.append(
            _item(
                title=row.get("text", ""),
                company=company,
                description=row.get("descriptionPlain") or html_to_text(row.get("description", "")),
                url=row.get("hostedUrl", ""),
                source=f"lever:{slug}",
                source_job_id=row.get("id", ""),
                location=categories.get("location", ""),
                employment_type=categories.get("commitment", ""),
                posted_date=str(row.get("createdAt", "")) or None,
                tags=[categories.get("team", "")] if categories.get("team") else [],
            )
        )
    return jobs


async def fetch_ashby(client: httpx.AsyncClient, company: str, slug: str) -> list[dict]:
    response = await _get(client, f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    payload = response.json()
    jobs = []
    for row in payload.get("jobs", [])[:500]:
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=company,
                description=html_to_text(row.get("descriptionHtml", "")),
                url=row.get("jobUrl", ""),
                source=f"ashby:{slug}",
                source_job_id=row.get("id", ""),
                location=row.get("location", ""),
                employment_type=row.get("employmentType", ""),
                posted_date=row.get("publishedAt"),
                tags=[row.get("department", "")] if row.get("department") else [],
            )
        )
    return jobs


async def fetch_workable(client: httpx.AsyncClient, company: str, slug: str) -> list[dict]:
    response = await _get(
        client, f"https://apply.workable.com/api/v1/widget/accounts/{slug}", params={"details": "true"}
    )
    payload = response.json()
    rows = payload.get("jobs", []) if isinstance(payload, dict) else []
    jobs = []
    for row in rows[:500]:
        location = row.get("location") or ""
        if isinstance(location, dict):
            location = (
                location.get("location_str")
                or ", ".join(
                    part for part in (location.get("city"), location.get("region"), location.get("country")) if part
                )
            )
        url = row.get("application_url") or row.get("url") or ""
        if url.startswith("/"):
            url = f"https://apply.workable.com{url}"
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("company") or company,
                description=html_to_text(row.get("description", "")),
                url=url,
                source=f"workable:{slug}",
                source_job_id=row.get("shortcode") or row.get("id", ""),
                location=location,
                employment_type=row.get("employment_type", ""),
                posted_date=row.get("published_on") or row.get("created_at"),
                raw={"workplace": row.get("workplace"), "department": row.get("department")},
            )
        )
    return jobs


async def fetch_recruitee(client: httpx.AsyncClient, company: str, slug: str) -> list[dict]:
    response = await _get(client, f"https://{slug}.recruitee.com/api/offers/")
    payload = response.json()
    rows = payload.get("offers", []) if isinstance(payload, dict) else []
    jobs = []
    for row in rows[:500]:
        location = row.get("location") or row.get("city") or ""
        if not location and row.get("country_code"):
            location = row.get("country_code")
        url = row.get("careers_apply_url") or row.get("careers_url") or row.get("url") or ""
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=company,
                description=html_to_text(row.get("description", "")),
                url=url,
                source=f"recruitee:{slug}",
                source_job_id=row.get("id", ""),
                location=location,
                work_mode="remote" if row.get("remote") is True else None,
                employment_type=row.get("employment_type") or row.get("job_type") or "",
                posted_date=row.get("published_at") or row.get("created_at"),
                tags=row.get("tags") or [],
                raw={"department": row.get("department"), "country_code": row.get("country_code")},
            )
        )
    return jobs


def _timestamp_to_iso(value) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.utcfromtimestamp(int(value)).isoformat()
    except (TypeError, ValueError, OverflowError):
        return str(value)[:40]


async def fetch_himalayas(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    query = (criteria.get("titles") or ["AI Engineer"])[0]
    response = await _get(
        client,
        "https://himalayas.app/jobs/api/search",
        params={"q": query, "worldwide": "true", "page": 1},
    )
    payload = response.json()
    rows = payload.get("jobs", []) if isinstance(payload, dict) else []
    if not rows:
        response = await _get(client, "https://himalayas.app/jobs/api", params={"limit": 100})
        payload = response.json()
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
    jobs = []
    for row in rows[:100]:
        restrictions = row.get("locationRestrictions") or []
        location = ", ".join(str(value) for value in restrictions) if restrictions else "Worldwide"
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("companyName") or row.get("company", ""),
                description=html_to_text(row.get("description") or row.get("excerpt", "")),
                url=row.get("applicationLink") or row.get("guid") or "",
                source="himalayas",
                source_job_id=row.get("guid") or row.get("applicationLink", ""),
                location=location,
                work_mode="remote",
                employment_type=row.get("employmentType", ""),
                posted_date=_timestamp_to_iso(row.get("pubDate")),
                tags=row.get("categories") or [],
                raw={
                    "company_slug": row.get("companySlug"),
                    "location_restrictions": restrictions,
                    "worldwide": not restrictions,
                },
            )
        )
    return jobs


async def fetch_jobicy(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    jobs = []
    seen: set[str] = set()
    for tag in ("ai", "python"):
        response = await _get(
            client,
            "https://jobicy.com/api/v2/remote-jobs",
            params={"count": 100, "geo": "anywhere", "tag": tag},
        )
        payload = response.json()
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
        for row in rows[:100]:
            key = str(row.get("id") or row.get("url") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            location = row.get("jobGeo", "") or "Remote"
            if str(location).strip().lower() in {"anywhere", "worldwide", "global"}:
                location = "Worldwide"
            jobs.append(
                _item(
                    title=row.get("jobTitle", ""),
                    company=row.get("companyName", ""),
                    description=html_to_text(row.get("jobDescription", "")),
                    url=row.get("url", ""),
                    source="jobicy",
                    source_job_id=row.get("id", ""),
                    location=location,
                    work_mode="remote",
                    employment_type=row.get("jobType", ""),
                    posted_date=row.get("pubDate"),
                    tags=row.get("jobIndustry") or [],
                    raw={
                        "job_level": row.get("jobLevel"),
                        "salary_min": row.get("salaryMin"),
                        "salary_max": row.get("salaryMax"),
                        "salary_currency": row.get("salaryCurrency"),
                    },
                )
            )
    return jobs


def _json_ld_jobs(page_html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(page_html or "", "html.parser")
    jobs: list[dict] = []
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        try:
            payload = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [payload]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            stack.extend(node.values())
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if "JobPosting" not in types:
                continue
            org = node.get("hiringOrganization") or {}
            location = node.get("jobLocation") or {}
            if isinstance(location, list):
                location = location[0] if location else {}
            address = (location or {}).get("address") or {}
            if isinstance(address, str):
                place = address
            else:
                place = ", ".join(
                    str(address.get(key))
                    for key in ("addressLocality", "addressRegion", "addressCountry")
                    if address.get(key)
                )
            job_url = str(node.get("url") or node.get("applicationUrl") or "")
            if job_url:
                job_url = urljoin(base_url, job_url)
            if not job_url:
                continue
            jobs.append(
                {
                    "title": node.get("title") or node.get("name") or "",
                    "company": org.get("name") if isinstance(org, dict) else "",
                    "description": html_to_text(str(node.get("description") or "")),
                    "url": job_url,
                    "location": place,
                    "posted_date": node.get("datePosted"),
                    "employment_type": node.get("employmentType") or "",
                }
            )
    return jobs




def _supported_ats_links(page_html: str, base_url: str) -> list[tuple[str, str]]:
    from urllib.parse import urljoin, urlparse

    found: list[tuple[str, str]] = []
    soup = BeautifulSoup(page_html or "", "html.parser")
    for anchor in soup.find_all("a", href=True):
        url = urljoin(base_url, str(anchor["href"]))
        host = (urlparse(url).hostname or "").lower()
        parts = [part for part in urlparse(url).path.split("/") if part]
        if host.endswith("greenhouse.io") and parts:
            found.append(("greenhouse", parts[0]))
        elif host == "jobs.lever.co" and parts:
            found.append(("lever", parts[0]))
        elif host == "jobs.ashbyhq.com" and parts:
            found.append(("ashby", parts[0]))
        elif host == "apply.workable.com" and parts:
            found.append(("workable", parts[0]))
        elif host.endswith(".recruitee.com"):
            found.append(("recruitee", host.split(".", 1)[0]))
    return list(dict.fromkeys(found))

async def fetch_career_pages(
    criteria: dict, client: httpx.AsyncClient, watchlist: list
) -> list[dict]:
    jobs: list[dict] = []
    ats_seen: set[tuple[str, str]] = set()
    for row in watchlist[:300]:
        domain = (row.domain or "").strip()
        if not domain:
            continue
        domain = re.sub(r"^https?://", "", domain).strip("/")
        robots = RobotFileParser()
        try:
            robots_response = await _get(client, f"https://{domain}/robots.txt")
            robots.parse(robots_response.text.splitlines())
        except (AppError, httpx.HTTPError):
            robots = None
        for path in ("/careers", "/jobs", "/work-with-us", "/join-us"):
            url = f"https://{domain}{path}"
            if robots is not None and not robots.can_fetch(USER_AGENT, url):
                continue
            try:
                response = await _get(client, url)
            except (AppError, httpx.HTTPError):
                continue
            for posting in _json_ld_jobs(response.text, str(response.url)):
                jobs.append(
                    _item(
                        title=posting["title"],
                        company=posting["company"] or row.company,
                        description=posting["description"],
                        url=posting["url"],
                        source=f"career_pages:{domain}",
                        source_job_id=posting["url"],
                        location=posting["location"],
                        employment_type=posting["employment_type"],
                        posted_date=posting["posted_date"],
                        raw={"career_page": url, "json_ld": True},
                    )
                )
                if len(jobs) >= 2000:
                    return jobs
            for ats_type, slug in _supported_ats_links(response.text, str(response.url)):
                key = (ats_type, slug)
                if key in ats_seen:
                    continue
                ats_seen.add(key)
                fetcher = ATS_FETCHERS.get(ats_type)
                if fetcher is None:
                    continue
                try:
                    jobs.extend(await fetcher(client, row.company, slug))
                except (AppError, httpx.HTTPError):
                    continue
                if len(jobs) >= 2000:
                    return jobs
    return jobs


ATS_FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "workable": fetch_workable,
    "recruitee": fetch_recruitee,
}


async def fetch_google_jobs(criteria: dict, client: httpx.AsyncClient) -> list[dict]:
    from app.core.security import secret_store
    from app.db.session import SessionLocal
    from app.services.discovery.google_jobs_usage import (
        google_jobs_status,
        record_google_jobs_success,
        release_google_jobs_search,
        reserve_google_jobs_search,
    )
    from app.services.discovery.source_settings import SERPAPI_SECRET_REF, get_web_search_settings

    api_key = secret_store.get(SERPAPI_SECRET_REF)
    db = SessionLocal()
    try:
        options = get_web_search_settings(db)
        status = google_jobs_status(
            db,
            has_key=bool(api_key),
            enabled=bool(options.get("enabled")),
        )
        if not status["ready"]:
            raise AppError(status["reason"])
        reserved = reserve_google_jobs_search(db)
        if reserved is None:
            raise AppError(
                f"Google Jobs free monthly limit reached; resumes {status['resets_on']}."
            )
        titles = criteria.get("titles") or []
        skills = criteria.get("skills") or []
        query = " ".join([*(titles[:1]), *(skills[:3])]) or "remote software engineer"
        params = {
            "engine": "google_jobs",
            "q": query,
            "hl": options.get("hl", "en"),
            "gl": options.get("gl", "us"),
            "api_key": api_key,
        }
        location = (criteria.get("locations") or [""])[0]
        if location:
            params["location"] = location
        posted_days = int(criteria.get("posted_within_days") or 0)
        if posted_days and posted_days <= 7:
            params["chips"] = "date_posted:week"
        try:
            response = await _get(client, "https://serpapi.com/search.json", params=params)
            payload = response.json()
            error = payload.get("error") if isinstance(payload, dict) else "invalid response"
            if error or not isinstance(payload, dict):
                raise AppError(f"Google Jobs search failed: {str(error)[:200]}")
        except Exception:
            release_google_jobs_search(db)
            raise
        record_google_jobs_success(db, query)
    finally:
        db.close()
    jobs = []
    for row in payload.get("jobs_results", [])[:100]:
        apply_options = [
            option for option in (row.get("apply_options") or []) if isinstance(option, dict)
        ]
        apply_link = next(
            (str(option.get("link")) for option in apply_options if option.get("link")), ""
        )
        share_link = str(row.get("share_link") or "")
        listing = share_link or apply_link
        if not listing:
            continue
        extensions = row.get("detected_extensions") or {}
        description = row.get("description") or ""
        salary_min, salary_max, currency = _salary_from(
            f"{extensions.get('salary', '')} {description[:4000]}"
        )
        jobs.append(
            _item(
                title=row.get("title", ""),
                company=row.get("company_name", ""),
                description=description,
                url=listing,
                source="google_jobs",
                source_job_id=str(row.get("job_id") or listing),
                location=row.get("location", ""),
                work_mode=None,
                employment_type=str(extensions.get("schedule_type", "")),
                posted_date=str(extensions.get("posted_at", "")) or None,
                tags=[row.get("via", "")] if row.get("via") else [],
                raw={
                    "via": row.get("via"),
                    "apply_options": apply_options,
                    "external_apply_url": apply_link,
                    "provider": "serpapi_google_jobs",
                },
            )
        )
        if apply_link:
            jobs[-1]["external_apply_url"] = apply_link
            jobs[-1]["company_careers_url"] = None
    return jobs


def job_payload_with_apply_link(item: dict) -> dict:
    """Normalise adapters that carry a pre-resolved external apply link."""
    external = item.pop("external_apply_url", None) or None
    if external:
        item["external_apply_url"] = external
    return item


async def fetch_watchlist(criteria: dict, client: httpx.AsyncClient, watchlist: list) -> list[dict]:
    jobs: list[dict] = []
    ats_seen: set[tuple[str, str]] = set()
    for row in watchlist[:300]:
        if not row.ats_type or not row.ats_slug:
            continue
        fetcher = ATS_FETCHERS.get(row.ats_type)
        if fetcher is None:
            continue
        try:
            jobs.extend(await fetcher(client, row.company, row.ats_slug))
        except (AppError, httpx.HTTPError):
            continue
    return jobs


async def run_source(name: str, criteria: dict, client: httpx.AsyncClient, watchlist: list | None = None) -> list[dict]:
    if name == "watchlist":
        return await fetch_watchlist(criteria, client, watchlist or [])
    if name == "career_pages":
        return await fetch_career_pages(criteria, client, watchlist or [])
    fetcher = {
        "remotive": fetch_remotive,
        "remoteok": fetch_remoteok,
        "arbeitnow": fetch_arbeitnow,
        "weworkremotely": fetch_weworkremotely,
        "himalayas": fetch_himalayas,
        "jobicy": fetch_jobicy,
        "google_jobs": fetch_google_jobs,
    }.get(name)
    if fetcher is None:
        raise AppError(f"Unknown discovery source '{name}'.")
    return await fetcher(criteria, client)


def normalize_slug(company: str) -> str:
    clean = re.sub(r"\b(inc|llc|ltd|gmbh|corp|corporation|limited|ai|hq)\b", " ", company.lower())
    return re.sub(r"[^a-z0-9]+", "-", clean).strip("-")


def slug_variants(company: str) -> list[str]:
    base = normalize_slug(company)
    raw = re.sub(r"[^a-z0-9]+", "", company.lower())
    variants = [base, raw, f"{base}-hq", f"{base}ai"]
    return list(dict.fromkeys(variant for variant in variants if variant))[:3]


async def resolve_ats(client: httpx.AsyncClient, company: str) -> tuple[str, str] | None:
    """Try public ATS board APIs for a company slug. Returns (ats_type, slug)."""
    for slug in slug_variants(company):
        for ats_type, fetcher in ATS_FETCHERS.items():
            try:
                jobs = await fetcher(client, company, slug)
            except (AppError, httpx.HTTPError):
                continue
            if jobs:
                return ats_type, slug
    return None


def timestamp_to_date(value: str | None) -> str:
    if not value:
        return ""
    return value[:10]


def now_iso() -> str:
    return datetime.utcnow().isoformat()
