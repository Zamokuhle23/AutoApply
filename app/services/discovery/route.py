from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ValidationFailure
from app.core.logging import get_logger
from app.core.timeutils import utcnow
from app.db.models import Job
from app.services import textutils
from app.services.activity import log_activity
from app.services.discovery.eligibility import extract_eligibility
from app.services.discovery.sources import canonicalize_url, validate_http_url
from app.services.discovery.throttle import parse_retry_after, throttle

log = get_logger(__name__)

PORTAL_HOSTS = {
    "linkedin.com": "LinkedIn",
    "indeed.com": "Indeed",
    "glassdoor.com": "Glassdoor",
    "wellfound.com": "Wellfound",
    "angel.co": "Wellfound",
    "remotive.com": "Remotive",
    "remoteok.com": "Remote OK",
    "remoteok.io": "Remote OK",
    "arbeitnow.com": "Arbeitnow",
    "weworkremotely.com": "We Work Remotely",
    "monster.com": "Monster",
    "dice.com": "Dice",
    "ziprecruiter.com": "ZipRecruiter",
    "himalayas.app": "Himalayas",
    "jobicy.com": "Jobicy",
    "workingnomads.com": "Working Nomads",
    "welcometothejungle.com": "Welcome to the Jungle",
    "google.com": "Google Jobs",
    "google.co.uk": "Google Jobs",
    "google.de": "Google Jobs",
}

ATS_HOSTS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "ashbyhq.com": "Ashby",
    "workable.com": "Workable",
    "smartrecruiters.com": "SmartRecruiters",
    "myworkdayjobs.com": "Workday",
    "workday.com": "Workday",
    "icims.com": "iCIMS",
    "taleo.net": "Taleo",
    "successfactors.com": "SuccessFactors",
    "jobvite.com": "Jobvite",
    "recruitee.com": "Recruitee",
    "teamtailor.com": "Teamtailor",
    "bamboohr.com": "BambooHR",
    "personio.de": "Personio",
    "personio.com": "Personio",
}

SOURCE_PORTAL_PREFIXES = {
    "remotive", "remoteok", "arbeitnow", "weworkremotely", "himalayas", "jobicy",
    "linkedin", "indeed", "wellfound", "google_jobs",
}

APPLY_TEXT = re.compile(r"\b(apply(?: now| here| for this (?:job|role))?|start (?:your )?application)\b", re.I)
SENSITIVE_QUERY_KEYS = {"token", "auth", "session", "key", "email", "sig", "signature", "jwt"}


@dataclass
class FetchResult:
    ok: bool
    final_url: str = ""
    status_code: int = 0
    text: str = ""
    chain: list[str] = field(default_factory=list)
    error: str = ""
    blocked: bool = False


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def provider_for_host(host: str) -> str:
    host = host.lower()
    for domain, provider in ATS_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return provider
    for domain, provider in PORTAL_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return provider
    return ""


def is_portal(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in PORTAL_HOSTS)


def is_ats(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in ATS_HOSTS)


def ats_board_url(provider: str, url: str) -> str | None:
    host = _host(url)
    parts = [part for part in urlparse(url).path.split("/") if part]
    if provider == "Greenhouse":
        slug = parts[1] if parts and parts[0] == "boards" and len(parts) > 1 else (parts[0] if parts else "")
        return f"https://boards.greenhouse.io/{slug}" if slug else None
    if provider == "Lever":
        slug = parts[0] if parts else ""
        return f"https://jobs.lever.co/{slug}" if slug else None
    if provider == "Ashby":
        slug = parts[1] if parts and parts[0] == "job-board" and len(parts) > 1 else (parts[0] if parts else "")
        return f"https://jobs.ashbyhq.com/{slug}" if slug else None
    if provider == "Workable":
        slug = parts[0] if parts else ""
        return f"https://apply.workable.com/{slug}" if slug else None
    if provider == "Recruitee":
        subdomain = (host.split(".")[0] if host else "") or ""
        return f"https://{subdomain}.recruitee.com" if subdomain else None
    return None


def sanitize_url_for_audit(url: str) -> str:
    parsed = urlparse(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if key.lower() not in SENSITIVE_QUERY_KEYS
    ]
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", urlencode(query), ""))


def classify_route(
    listing_url: str,
    external_apply_url: str | None,
    *,
    source: str = "",
    raw: dict | None = None,
) -> tuple[str, str, str]:
    """Return (application_route, application_provider, evidence)."""
    raw = raw or {}
    external = external_apply_url or ""
    listing_host = _host(listing_url)
    external_host = _host(external)
    listing_provider = provider_for_host(listing_host)
    external_provider = provider_for_host(external_host)
    source_key = source.split(":", 1)[0]
    native_meta = bool(
        raw.get("easy_apply") or raw.get("native_apply") or raw.get("direct_apply")
    )

    if external and not is_portal(external):
        provider = external_provider if is_ats(external) else "employer site"
        return (
            "APPLY_EXTERNALLY",
            provider,
            f"Apply URL points to {external_host or 'an external site'}"
            + (f" ({provider})" if is_ats(external) else ""),
        )
    if external and is_portal(external):
        if native_meta and (source_key in SOURCE_PORTAL_PREFIXES or is_portal(listing_url)):
            return (
                "QUICK_APPLY",
                external_provider or listing_provider or "job platform",
                f"Source metadata reports a native application flow on {external_provider or external_host}.",
            )
        return (
            "UNKNOWN",
            external_provider or "job platform",
            "The apply link stays on a job platform without verified native-apply metadata.",
        )
    if not external:
        if is_ats(listing_url):
            return (
                "APPLY_EXTERNALLY",
                listing_provider or "ATS",
                f"Listing is hosted directly on {listing_provider or 'an ATS'}.",
            )
        if is_portal(listing_url):
            return (
                "UNKNOWN",
                listing_provider or "job platform",
                "Only a job-platform URL is available; no verified native-apply metadata.",
            )
        if listing_host:
            return (
                "APPLY_EXTERNALLY",
                "employer site",
                f"Listing is hosted on the employer domain {listing_host}.",
            )
    return "UNKNOWN", "", "No reliable application-route evidence."


def _collect_json_ld(soup: BeautifulSoup) -> tuple[list[str], str | None, dict]:
    candidates: list[str] = []
    canonical = None
    meta: dict = {}
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        try:
            payload = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [payload]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
                continue
            if not isinstance(item, dict):
                continue
            stack.extend(item.values())
            types = item.get("@type")
            types = types if isinstance(types, list) else [types]
            if "JobPosting" not in types:
                continue
            if isinstance(item.get("directApply"), bool):
                meta["direct_apply"] = meta.get("direct_apply") or item["directApply"]
            for key in ("applicationUrl", "url", "sameAs"):
                value = item.get(key)
                if isinstance(value, str) and value.startswith(("http://", "https://")):
                    candidates.append(value)
    link = soup.find("link", attrs={"rel": re.compile("canonical", re.I)})
    if link and link.get("href"):
        canonical = str(link["href"])
    return candidates, canonical, meta


def extract_candidates(html: str, base_url: str) -> tuple[list[tuple[int, str]], str | None, str | None, dict]:
    soup = BeautifulSoup(html or "", "html.parser")
    json_ld_candidates, canonical, meta = _collect_json_ld(soup)
    scored: dict[str, int] = {}
    careers_url: str | None = None

    def add(href: str, bonus: int) -> None:
        nonlocal careers_url
        if not href:
            return
        href = href.strip()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            return
        absolute = urljoin(base_url, href)
        if not absolute.startswith(("http://", "https://")):
            return
        absolute = absolute.split("#", 1)[0]
        if absolute.rstrip("/") == base_url.rstrip("/"):
            return
        score = bonus
        if is_ats(absolute):
            score += 5
        if is_portal(absolute) and not is_portal(base_url):
            score += 1
        scored[absolute] = max(scored.get(absolute, 0), score)

    for href in json_ld_candidates:
        add(href, 4)
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        text = textutils.normalize_ws(anchor.get_text(" ", strip=True))
        if "career" in text.lower() and careers_url is None:
            careers_url = urljoin(base_url, href)
        if APPLY_TEXT.search(text):
            add(href, 6)
        elif is_ats(href) or is_ats(urljoin(base_url, href)):
            add(href, 3)
        elif any(word in href.lower() for word in ("apply", "application", "jobs/apply")):
            add(href, 3)
    ranked = sorted(
        ((score, url) for url, score in scored.items() if score >= 3),
        key=lambda pair: pair[0],
        reverse=True,
    )
    return ranked[:6], canonical, careers_url, meta


async def fetch_with_redirects(
    client: httpx.AsyncClient, url: str, *, max_hops: int = 5
) -> FetchResult:
    current = url
    chain: list[str] = []
    for _ in range(max_hops):
        try:
            validate_http_url(current)
        except AppError as exc:
            return FetchResult(
                ok=False,
                final_url=current,
                chain=chain,
                error=exc.message,
                blocked=True,
            )
        chain.append(sanitize_url_for_audit(current))
        await throttle.wait(current)
        try:
            response = await client.get(current, follow_redirects=False)
        except httpx.HTTPError as exc:
            return FetchResult(ok=False, final_url=current, chain=chain, error=f"{type(exc).__name__}: {str(exc)[:120]}")
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                break
            nxt = urljoin(current, location)
            if not nxt.startswith(("http://", "https://")):
                break
            current = nxt
            continue
        if response.status_code in {401, 403, 429} or response.status_code == 999:
            retry_after = parse_retry_after(response.headers)
            if retry_after:
                throttle.note_retry_after(current, retry_after)
            return FetchResult(
                ok=False,
                final_url=current,
                status_code=response.status_code,
                chain=chain,
                error=f"HTTP {response.status_code}",
                blocked=True,
            )
        if response.status_code >= 400:
            return FetchResult(
                ok=False,
                final_url=current,
                status_code=response.status_code,
                chain=chain,
                error=f"HTTP {response.status_code}",
            )
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type:
            return FetchResult(
                ok=False,
                final_url=current,
                status_code=response.status_code,
                chain=chain,
                error="Response was not HTML.",
            )
        return FetchResult(
            ok=True,
            final_url=str(response.url),
            status_code=response.status_code,
            text=response.text[:2_000_000],
            chain=chain,
        )
    return FetchResult(ok=False, final_url=current, chain=chain, error="Too many or invalid redirects.")


def _update_eligibility(job: Job) -> None:
    info = extract_eligibility(job.description, job.location, job.work_mode)
    job.eligibility = info
    job.global_remote_eligibility = info["status"]


async def resolve_job_route(
    db: Session,
    job: Job,
    *,
    client: httpx.AsyncClient | None = None,
    verify_external: bool = True,
) -> dict:
    listing = job.listing_url or job.application_url
    job.listing_url = listing or job.application_url
    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=20,
        follow_redirects=False,
        headers={"User-Agent": "AutoApply/0.1 (local job-search assistant)"},
    )
    try:
        if (
            job.external_apply_url
            and is_ats(job.external_apply_url)
            and job.route_resolution_status in {"unresolved", "needs_review", "ambiguous"}
        ):
            route, provider, evidence = classify_route(
                listing, job.external_apply_url, source=job.source, raw=job.raw or {}
            )
            job.application_route = route
            job.application_provider = provider
            job.application_route_evidence = (
                evidence + " Pre-resolved apply URL supplied by the source."
            )
            job.route_resolution_status = "resolved"
            job.application_url = job.external_apply_url
            job.company_careers_url = ats_board_url(provider, job.external_apply_url)
            job.route_resolved_at = utcnow()
            _update_eligibility(job)
            db.commit()
            return {
                "status": "resolved",
                "route": route,
                "provider": provider,
                "external_apply_url": job.external_apply_url,
                "evidence": job.application_route_evidence,
            }

        if not listing.startswith(("http://", "https://")):
            job.application_route = "UNKNOWN"
            job.application_provider = ""
            job.application_route_evidence = "Listing has no public HTTP(S) URL to resolve."
            job.route_resolution_status = "unavailable"
            job.route_resolved_at = utcnow()
            _update_eligibility(job)
            db.commit()
            return {
                "status": "unavailable",
                "route": job.application_route,
                "provider": job.application_provider,
                "external_apply_url": job.external_apply_url,
                "error": "No HTTP(S) listing URL.",
            }

        page = await fetch_with_redirects(http, listing)
        chain = page.chain
        if not page.ok:
            route, provider, evidence = classify_route(
                listing, job.external_apply_url, source=job.source, raw=job.raw
            )
            job.application_route = route
            job.application_provider = provider
            job.application_route_evidence = evidence + f" Page resolution failed: {page.error}"
            job.route_resolution_status = "blocked" if page.blocked else "unavailable"
            if job.external_apply_url and not is_ats(job.external_apply_url):
                job.raw = {**(job.raw or {}), "candidate_apply_url": job.external_apply_url}
                job.external_apply_url = None
            job.redirect_chain = chain
            job.route_resolved_at = utcnow()
            _update_eligibility(job)
            db.commit()
            return {
                "status": job.route_resolution_status,
                "route": route,
                "provider": provider,
                "external_apply_url": job.external_apply_url,
                "error": page.error,
            }

        candidates, canonical_href, careers_href, meta = extract_candidates(page.text, page.final_url)
        if canonical_href:
            job.canonical_url = canonicalize_url(urljoin(page.final_url, canonical_href))
        elif not job.canonical_url:
            job.canonical_url = canonicalize_url(page.final_url)
        if meta.get("direct_apply"):
            job.raw = {**(job.raw or {}), "direct_apply": True}

        external: str | None = None
        status = "needs_review"
        resolution_note = ""
        if candidates:
            top_score, top_url = candidates[0]
            second = candidates[1] if len(candidates) > 1 else None
            external = top_url
            if second and top_score - second[0] <= 1 and _host(second[1]) != _host(top_url):
                status = "ambiguous"
                resolution_note = "Multiple similarly ranked application links found."
            else:
                status = "resolved"
            if verify_external and not is_ats(external):
                check = await fetch_with_redirects(http, external, max_hops=3)
                chain.extend(check.chain)
                if check.ok:
                    external = check.final_url
                    nested, nested_canonical, _, _ = extract_candidates(
                        check.text, check.final_url
                    )
                    canonical_abs = (
                        urljoin(check.final_url, nested_canonical)
                        if nested_canonical
                        else None
                    )
                    if canonical_abs and not is_portal(canonical_abs):
                        external = canonical_abs
                    elif is_portal(external) and nested:
                        ats_links = [url for _, url in nested if is_ats(url)]
                        if ats_links:
                            external = ats_links[0]
                    if is_ats(external):
                        status = "resolved"
                        resolution_note = "Apply page points to a verified ATS application URL."
                elif check.blocked:
                    status = "blocked"
                    resolution_note = "External application page blocked automated access; URL kept for manual use."
                else:
                    status = "needs_review"
                    resolution_note = f"External apply page could not be verified: {check.error}"
        else:
            external = page.final_url if not is_portal(page.final_url) else job.external_apply_url
            resolution_note = (
                "No separate apply link found; using the listing URL."
                if external
                else "No employer/ATS application link found on the listing page."
            )

        route, provider, evidence = classify_route(
            listing, external, source=job.source, raw=job.raw or {}
        )
        if route == "UNKNOWN" and status == "resolved":
            status = "needs_review"
        if resolution_note:
            evidence = f"{evidence} {resolution_note}"

        if external and status != "resolved":
            job.raw = {**(job.raw or {}), "candidate_apply_url": external}
            external = None
        if external and external.startswith(("http://", "https://")):
            job.external_apply_url = external
            if route in {"APPLY_EXTERNALLY", "QUICK_APPLY"}:
                job.application_url = external
            job.company_careers_url = (
                ats_board_url(provider, external)
                if is_ats(external)
                else careers_href or (f"{urlparse(external).scheme}://{_host(external)}" if not is_portal(external) else None)
            )
        job.application_route = route
        job.application_provider = provider
        job.application_route_evidence = evidence[:2000]
        job.route_resolution_status = status
        job.redirect_chain = list(dict.fromkeys(chain))[:12]
        job.route_resolved_at = utcnow()
        _update_eligibility(job)
        db.commit()
        return {
            "status": status,
            "route": route,
            "provider": provider,
            "external_apply_url": job.external_apply_url,
            "evidence": evidence,
            "redirect_chain": job.redirect_chain,
        }
    finally:
        if owns_client:
            await http.aclose()


async def resolve_pending_routes(
    db: Session, *, limit: int = 10, client: httpx.AsyncClient | None = None
) -> dict:
    from app.core.config import get_settings

    throttle.reset_budget()
    limit = max(1, min(int(limit or get_settings().discovery_resolve_limit), 50))
    jobs = list(
        db.scalars(
            select(Job)
            .where(Job.route_resolution_status.in_(["unresolved", "needs_review", "ambiguous"]))
            .order_by(Job.id.desc())
            .limit(limit)
        ).all()
    )
    resolved = 0
    errors: list[str] = []
    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=20,
        follow_redirects=False,
        headers={"User-Agent": "AutoApply/0.1 (local job-search assistant)"},
    )
    try:
        for job in jobs:
            try:
                result = await resolve_job_route(db, job, client=http)
                if result.get("status") == "resolved":
                    resolved += 1
            except (AppError, ValidationFailure) as exc:
                errors.append(f"job {job.id}: {exc.message}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"job {job.id}: {type(exc).__name__}")
        if jobs:
            from app.services.exports.csv_export import export_after_batch

            export_after_batch(db)
            log_activity(
                db,
                "application_routes_resolved",
                f"Resolved {resolved}/{len(jobs)} application route(s).",
                meta={"resolved": resolved, "attempted": len(jobs), "errors": errors[:5]},
            )
        return {"attempted": len(jobs), "resolved": resolved, "errors": errors[:10]}
    finally:
        if owns_client:
            await http.aclose()
