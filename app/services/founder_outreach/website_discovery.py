from __future__ import annotations

import asyncio
import hashlib
import re
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from app.core.errors import AppError
from app.core.security import scan_injection
from app.core.timeutils import iso, utcnow
from app.services import textutils
from app.services.discovery.route import fetch_with_redirects
from app.services.discovery.sources import canonicalize_url, html_to_text, validate_http_url

USER_AGENT = "AutoApply/0.1 (local job-search assistant)"
DEFAULT_MAX_PAGES = 6
MAX_TEXT_CHARS = 18000

COMMON_PATHS = [
    ("/about", 6),
    ("/about-us", 6),
    ("/company", 5),
    ("/product", 6),
    ("/products", 6),
    ("/platform", 5),
    ("/solutions", 5),
    ("/features", 4),
    ("/customers", 5),
    ("/case-studies", 4),
    ("/pricing", 3),
    ("/careers", 4),
    ("/jobs", 4),
    ("/blog", 2),
    ("/news", 2),
]

LINK_TERMS = [
    ("about", 6),
    ("company", 5),
    ("product", 6),
    ("platform", 5),
    ("solution", 5),
    ("feature", 4),
    ("customer", 5),
    ("case stud", 4),
    ("pricing", 3),
    ("career", 4),
    ("job", 4),
    ("blog", 2),
    ("news", 2),
]

SKIP_TERMS = (
    "login",
    "signin",
    "sign in",
    "signup",
    "sign up",
    "register",
    "privacy",
    "terms",
    "legal",
    "cookie",
    "contact",
    "support",
    "demo",
    "book a",
    "request a",
    "mailto",
    "tel:",
    "javascript:",
)

SKIP_EXTENSIONS = (
    ".pdf",
    ".zip",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".css",
    ".js",
    ".xml",
    ".rss",
    ".mp4",
    ".mp3",
)


def _host_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


def _same_site(base_url: str, candidate: str) -> bool:
    base = _host_key(base_url)
    host = _host_key(candidate)
    return bool(base and host and (host == base or host.endswith("." + base)))


def _parse_page(html: str, url: str, *, status: int = 200) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    title = ""
    for attrs in (
        {"property": "og:title"},
        {"name": "twitter:title"},
    ):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            title = textutils.normalize_ws(str(tag["content"]))
            break
    if not title and soup.title:
        title = textutils.normalize_ws(soup.title.get_text(" ", strip=True))
    if not title:
        heading = soup.find("h1")
        title = textutils.normalize_ws(heading.get_text(" ", strip=True)) if heading else ""

    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta_description = ""
    if meta and meta.get("content"):
        meta_description = textutils.normalize_ws(str(meta["content"]))

    text = html_to_text(html)[:MAX_TEXT_CHARS]
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {
        "url": canonicalize_url(url),
        "final_url": url,
        "title": title[:300],
        "meta_description": meta_description[:1000],
        "text": text,
        "text_excerpt": text[:2500],
        "content_hash": digest,
        "http_status": status,
        "retrieved_at": iso(utcnow()) or "",
        "injection_flags": scan_injection(text)[:20],
        "status": "ok",
        "error": "",
    }


def _candidate_urls(html: str, base_url: str) -> list[str]:
    base_host = _host_key(base_url)
    scores: dict[str, int] = {}
    soup = BeautifulSoup(html or "", "html.parser")
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        parsed = urlparse(absolute)
        if parsed.scheme not in {"http", "https"}:
            continue
        if parsed.hostname and _host_key(absolute) != base_host and not _host_key(
            absolute
        ).endswith("." + base_host):
            continue
        path = (parsed.path or "/").lower()
        if any(path.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue
        label = textutils.normalize_ws(anchor.get_text(" ", strip=True)).lower()
        haystack = f"{label} {path}"
        if any(term in haystack for term in SKIP_TERMS):
            continue
        score = 0
        for term, value in LINK_TERMS:
            if term in haystack:
                score = max(score, value)
        if score:
            scores[canonicalize_url(absolute)] = max(
                scores.get(canonicalize_url(absolute), 0), score
            )

    base = base_url.rstrip("/")
    for path, score in COMMON_PATHS:
        scores.setdefault(canonicalize_url(base + path), score)
    return [
        url
        for url, _ in sorted(
            scores.items(), key=lambda pair: (-pair[1], len(pair[0]), pair[0])
        )
    ]




async def _fetch_with_retry(
    client: httpx.AsyncClient, url: str, *, max_hops: int = 4
):
    result = await fetch_with_redirects(client, url, max_hops=max_hops)
    retryable = (
        not result.ok
        and not result.blocked
        and (
            result.status_code >= 500
            or result.status_code == 0
            or "timed out" in (result.error or "").lower()
            or "timeout" in (result.error or "").lower()
        )
    )
    if retryable:
        await asyncio.sleep(0.25)
        result = await fetch_with_redirects(client, url, max_hops=max_hops)
    return result


async def _robots_for(
    client: httpx.AsyncClient, base_url: str
) -> tuple[RobotFileParser | None, bool]:
    parsed = urlparse(base_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    result = await fetch_with_redirects(client, robots_url, max_hops=2)
    if result.ok:
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(result.text.splitlines())
        return parser, False
    if result.status_code in {401, 403} or result.blocked:
        return None, True
    return None, False


def _robots_allowed(parser: RobotFileParser | None, url: str) -> bool:
    return parser is None or parser.can_fetch(USER_AGENT, url)


async def discover_pages(
    startup,
    *,
    client: httpx.AsyncClient | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> dict:
    """Discover and fetch a small set of official pages for one startup."""
    website = (getattr(startup, "website", "") or "").strip()
    if not website:
        return {
            "pages": [],
            "errors": ["Startup has no website URL."],
            "status": "failed",
            "base_url": "",
            "robots_blocked": False,
        }
    try:
        validate_http_url(website)
    except AppError as exc:
        return {
            "pages": [],
            "errors": [exc.message],
            "status": "blocked",
            "base_url": website,
            "robots_blocked": False,
        }
    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=20,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain"},
    )
    pages: list[dict] = []
    errors: list[str] = []
    try:
        robots, robots_blocked = await _robots_for(http, website)
        if robots_blocked:
            return {
                "pages": [],
                "errors": ["robots.txt disallows automated access for this site."],
                "status": "blocked",
                "base_url": website,
                "robots_blocked": True,
            }
        if not _robots_allowed(robots, website):
            return {
                "pages": [],
                "errors": ["robots.txt disallows the homepage."],
                "status": "blocked",
                "base_url": website,
                "robots_blocked": True,
            }
        home = await _fetch_with_retry(http, website)
        if not home.ok:
            return {
                "pages": [],
                "errors": [f"Homepage: {home.error or 'fetch failed'}"],
                "status": "blocked" if home.blocked else "failed",
                "base_url": website,
                "robots_blocked": False,
            }
        if _host_key(home.final_url) != _host_key(website):
            robots, robots_blocked = await _robots_for(http, home.final_url)
            if robots_blocked:
                return {
                    "pages": [],
                    "errors": ["robots.txt disallows automated access for this site."],
                    "status": "blocked",
                    "base_url": home.final_url,
                    "robots_blocked": True,
                }
            if not _robots_allowed(robots, home.final_url):
                return {
                    "pages": [],
                    "errors": ["robots.txt disallows the homepage."],
                    "status": "blocked",
                    "base_url": home.final_url,
                    "robots_blocked": True,
                }
        page = _parse_page(home.text, home.final_url, status=home.status_code)
        pages.append(page)
        candidates = _candidate_urls(home.text, home.final_url)
        limit = max(1, min(int(max_pages or DEFAULT_MAX_PAGES), 12))
        for url in candidates:
            if len(pages) >= limit:
                break
            if any(page["url"] == canonicalize_url(url) for page in pages):
                continue
            if not _same_site(home.final_url, url):
                continue
            if not _robots_allowed(robots, url):
                errors.append(f"robots.txt disallows {url}")
                continue
            result = await _fetch_with_retry(http, url, max_hops=4)
            if not result.ok:
                if result.status_code != 404:
                    errors.append(f"{url}: {result.error or 'fetch failed'}")
                continue
            final_url = canonicalize_url(result.final_url)
            if any(page["url"] == final_url for page in pages):
                continue
            pages.append(_parse_page(result.text, final_url, status=result.status_code))
        return {
            "pages": pages,
            "errors": errors,
            "status": "ok" if pages else "failed",
            "base_url": home.final_url,
            "robots_blocked": False,
        }
    finally:
        if owns_client:
            await http.aclose()
