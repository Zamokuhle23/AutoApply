from __future__ import annotations

import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from app.core.errors import AppError, ValidationFailure
from app.core.logging import get_logger
from app.services import textutils

log = get_logger(__name__)

MAX_PAGE_BYTES = 3 * 1024 * 1024
TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref", "source", "gh_src"}


def validate_http_url(url: str, *, allow_private: bool = False) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValidationFailure("Enter a URL.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValidationFailure("Only http(s) URLs are supported.")
    if not parsed.hostname:
        raise ValidationFailure("The URL has no host.")
    if not allow_private:
        try:
            infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443)
            for info in infos:
                address = ipaddress.ip_address(info[4][0])
                if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
                    raise ValidationFailure("Local and private network URLs are not allowed.")
        except socket.gaierror:
            pass
        except ValueError:
            pass
    return raw


def canonicalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False) if k.lower() not in TRACKING_PARAMS]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, "", urlencode(query), "")
    )


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def parse_html_job(html: str, url: str) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    title = ""
    company = ""
    for attr, key in (("property", "og:title"), ("name", "twitter:title")):
        tag = soup.find("meta", attrs={attr: key})
        if tag and tag.get("content"):
            title = tag["content"].strip()
            break
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else ""
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    site = soup.find("meta", attrs={"property": "og:site_name"})
    if site and site.get("content"):
        company = site["content"].strip()
    if not company:
        company = (urlparse(url).hostname or "").replace("www.", "").split(".")[0].title()

    description = html_to_text(html)
    location = ""
    location_tag = soup.find(attrs={"data-testid": "job-location"}) or soup.find(attrs={"class": "location"})
    if location_tag:
        location = location_tag.get_text(" ", strip=True)[:200]

    salary_min, salary_max, currency = textutils.parse_salary(description[:8000])
    return {
        "title": textutils.normalize_ws(title)[:300],
        "company": textutils.normalize_ws(company)[:300],
        "location": location,
        "work_mode": textutils.detect_work_mode(description[:4000], location),
        "description": description,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "currency": currency,
        "application_url": url,
        "source": "url_import",
        "raw": {"url": url, "html_length": len(html or "")},
    }


async def fetch_page(url: str, *, client: httpx.AsyncClient | None = None) -> dict:
    validate_http_url(url)
    headers = {
        "User-Agent": "AutoApply/0.1 (local job-search assistant; respectful single-page fetch)",
        "Accept": "text/html,application/xhtml+xml",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=25, follow_redirects=True, headers=headers)
    try:
        response = await http.get(url, headers=headers)
        if response.status_code >= 400:
            raise AppError(
                f"The job page returned HTTP {response.status_code}. Add the job manually instead."
            )
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type:
            raise AppError(
                "The URL did not return an HTML job page. Add the listing manually instead."
            )
        if len(response.content) > MAX_PAGE_BYTES:
            raise AppError("The page is too large to import.")
        return {"html": response.text, "final_url": str(response.url)}
    finally:
        if owns_client:
            await http.aclose()


async def import_job_from_url(url: str, *, client: httpx.AsyncClient | None = None) -> dict:
    page = await fetch_page(url, client=client)
    parsed = parse_html_job(page["html"], page["final_url"])
    if not parsed["title"]:
        raise AppError("Could not detect a job title on that page. Enter the job manually.")
    return parsed
