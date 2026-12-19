from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import quote_plus

from dateutil import parser as date_parser

from app.schemas.profile import ProfileData
from app.services import textutils

ROLE_FAMILIES = {
    "AI/ML": [
        "machine learning", "ml", "ai", "artificial intelligence", "llm", "nlp",
        "pytorch", "tensorflow", "deep learning", "data scientist", "computer vision",
        "generative ai", "genai", "mlops",
    ],
    "Backend": [
        "backend", "back-end", "api", "python", "fastapi", "django", "flask",
        "postgresql", "sql", "microservices", "node.js", "golang", "java",
    ],
    "Data": ["data engineer", "data pipeline", "airflow", "spark", "dbt", "etl"],
    "Platform/DevOps": ["devops", "platform engineer", "kubernetes", "terraform", "sre", "aws", "docker"],
}

TITLE_GENERIC = {
    "engineer", "developer", "senior", "junior", "mid", "lead", "staff", "principal",
    "manager", "architect", "software", "remote", "full", "time", "fulltime",
}

EXCLUDE_TERMS = ["unpaid", "commission only", "internship", "volunteer"]

DEFAULT_SOURCES = ["remotive", "remoteok", "arbeitnow", "weworkremotely", "himalayas", "jobicy"]
ALL_SOURCES = DEFAULT_SOURCES + ["watchlist", "google_jobs", "career_pages"]

TARGET_TITLES = [
    "AI Engineer",
    "Artificial Intelligence Engineer",
    "Applied AI Engineer",
    "AI Systems Engineer",
    "Machine Learning Engineer",
    "ML Engineer",
    "Machine Learning Developer",
    "Python Engineer",
    "Python Developer",
    "Python Software Engineer",
    "Backend Python Engineer",
]

TARGET_TITLE_PATTERNS = [
    (re.compile(r"\b(ai|artificial intelligence|applied ai|ai systems)\s+(engineer|developer)\b", re.I), 1.0),
    (re.compile(r"\b(machine learning|ml)\s+(engineer|developer)\b", re.I), 1.0),
    (re.compile(r"\b(python)\s+(engineer|developer|software engineer)\b", re.I), 1.0),
    (re.compile(r"\bbackend\s+python\s+(engineer|developer)\b", re.I), 1.0),
    (re.compile(r"\bbackend\s+(engineer|developer)\b", re.I), 0.6),
    (re.compile(r"\b(ai|ml|llm|artificial intelligence)\b.*\b(engineer|developer)\b", re.I), 0.75),
    (re.compile(r"\b(python)\b.*\b(engineer|developer)\b", re.I), 0.75),
]


def _title_tokens(text: str) -> set[str]:
    tokens = textutils.keyword_tokens(text)
    tokens.update(re.findall(r"\b(?:ai|ml|qa|ux|ui)\b", (text or "").lower()))
    return {token for token in tokens if token not in TITLE_GENERIC}


def target_title_score(title: str, target_titles: list[str] | None = None) -> float:
    """How closely a job title matches the candidate's target titles."""
    best = title_relevance(title)
    job_tokens = _title_tokens(title)
    for target in target_titles or []:
        target_tokens = _title_tokens(target)
        if not target_tokens or not job_tokens:
            continue
        overlap = len(target_tokens & job_tokens) / len(target_tokens)
        if target_tokens <= job_tokens:
            best = max(best, 0.95)
        elif overlap >= 0.75:
            best = max(best, 0.85)
        elif overlap >= 0.5:
            best = max(best, 0.6)
    return best


def title_relevance(title: str) -> float:
    value = (title or "").strip()
    for pattern, score in TARGET_TITLE_PATTERNS:
        if pattern.search(value):
            return score
    return 0.0

US_ONLY_MARKERS = [
    "us only", "u.s. only", "united states only", "must be located in the us",
    "must reside in the united states", "us-based only", "us based only",
    "authorized to work in the us only",
]


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        value = textutils.normalize_ws(str(item))
        key = value.lower()
        if value and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _profile_families(data: ProfileData) -> list[str]:
    skills = " ".join(skill.name for skill in data.skills).lower()
    skills += " " + (data.headline or "").lower()
    families = []
    for family, needles in ROLE_FAMILIES.items():
        if any(needle in skills for needle in needles):
            families.append(family)
    if not families:
        families = ["Backend"]
    return families


def build_criteria(
    data: ProfileData,
    *,
    sources: list[str] | None = None,
    max_results: int = 40,
    include_startups: bool = True,
) -> dict:
    """Derive a discovery search from the verified resume/profile."""
    titles = _dedupe(
        list(data.preferences.target_titles)
        + [item.title for item in data.experience[:3] if item.title]
        + ([data.headline] if data.headline else [])
    )[:4]
    if not titles:
        titles = ["Backend Engineer"]
    skills = _dedupe([skill.name for skill in data.skills if skill.name])[:12]
    families = _profile_families(data)
    family_terms: list[str] = []
    for family in families:
        family_terms.extend(ROLE_FAMILIES[family][:6])
    synonyms = _dedupe(family_terms + titles + skills)
    locations = _dedupe(
        list(data.preferences.target_locations)
        + ([data.location] if data.location else [])
    )
    if not locations:
        locations = ["EMEA", "Global"]
    countries = []
    if data.location:
        countries.append(data.location.split(",")[-1].strip())
    if not countries:
        countries = ["Eswatini"]
    modes = [mode.lower() for mode in data.preferences.work_modes]
    remote_only = not modes or "remote" in modes or "hybrid" in modes
    return {
        "titles": titles,
        "skills": skills,
        "keywords": synonyms[:20],
        "role_families": families,
        "locations": locations,
        "eligible_countries": list(dict.fromkeys([*countries, "Eswatini", "Swaziland"])),
        "eligible_regions": ["Africa", "EMEA", "Global", "Worldwide"],
        "target_titles": TARGET_TITLES,
        "min_profile_similarity": 0.075,
        "remote_only": remote_only,
        "regions": ["Africa", "EMEA", "Global", "Worldwide"],
        "exclude_terms": EXCLUDE_TERMS,
        "sources": sources or DEFAULT_SOURCES,
        "max_results": max_results,
        "min_fit": 0,
        "include_startups": include_startups,
        "employment_types": list(data.preferences.employment_types),
        "salary_floor": data.preferences.min_salary,
        "salary_currency": data.preferences.currency,
        "posted_within_days": 30,
        "seniority": [],
        "exclude_ineligible": False,
        "timezone_overlap": "",
        "work_authorization": data.work_authorization,
        "resolve_routes": True,
    }


def normalize_criteria(criteria: dict) -> dict:
    criteria = dict(criteria or {})
    criteria.setdefault("titles", [])
    criteria.setdefault("skills", [])
    criteria.setdefault("keywords", [])
    criteria.setdefault("role_families", [])
    criteria.setdefault("locations", ["EMEA"])
    criteria.setdefault("eligible_countries", ["Eswatini", "Swaziland"])
    criteria.setdefault("eligible_regions", ["Africa", "EMEA", "Global", "Worldwide"])
    criteria.setdefault("target_titles", TARGET_TITLES)
    criteria.setdefault("min_profile_similarity", 0.075)
    criteria.setdefault("remote_only", True)
    criteria.setdefault("exclude_terms", EXCLUDE_TERMS)
    criteria.setdefault("sources", DEFAULT_SOURCES)
    criteria.setdefault("max_results", 40)
    criteria.setdefault("include_startups", True)
    criteria.setdefault("employment_types", [])
    criteria.setdefault("salary_floor", None)
    criteria.setdefault("salary_currency", "")
    criteria.setdefault("posted_within_days", 30)
    criteria.setdefault("seniority", [])
    criteria.setdefault("exclude_ineligible", False)
    criteria.setdefault("resolve_routes", True)
    criteria["sources"] = [source for source in criteria["sources"] if source in ALL_SOURCES]
    return criteria


def _match_terms(criteria: dict) -> set[str]:
    terms: set[str] = set()
    for value in criteria.get("keywords", []) + criteria.get("skills", []) + criteria.get("titles", []):
        for token in textutils.keyword_tokens(value):
            if token not in TITLE_GENERIC and len(token) > 2:
                terms.add(token)
    for family in criteria.get("role_families", []):
        for term in ROLE_FAMILIES.get(family, []):
            for token in textutils.keyword_tokens(term):
                terms.add(token)
    return terms


def _posted_age_days(value) -> int | None:
    if not value:
        return None
    try:
        parsed = date_parser.parse(str(value))
        if parsed.tzinfo:
            parsed = parsed.astimezone(tz=None).replace(tzinfo=None)
        return max(0, (datetime.utcnow() - parsed.replace(tzinfo=None)).days)
    except (ValueError, OverflowError, TypeError):
        return None


def _eligibility_for_item(item: dict) -> dict:
    from app.services.discovery.eligibility import extract_eligibility

    return extract_eligibility(
        str(item.get("description", "")),
        str(item.get("location", "")),
        str(item.get("work_mode", "") or "unknown"),
    )


def matches_criteria(
    item: dict, criteria: dict, *, profile_similarity=None
) -> tuple[bool, float]:
    text = " ".join(
        str(item.get(key, "")) for key in ("title", "description", "location")
    ).lower()
    if any(term in text for term in criteria.get("exclude_terms", [])):
        return False, 0.0
    eligibility = _eligibility_for_item(item)
    status = eligibility["status"]
    if status == "not_remote":
        return False, 0.0
    if status in {"country_specific", "regional"}:
        scope = " ".join(
            [
                *eligibility.get("countries", []),
                *eligibility.get("regions", []),
                *eligibility.get("restriction_evidence", []),
            ]
        ).lower()
        allowed_countries = [
            str(value).lower()
            for value in criteria.get("eligible_countries", ["Eswatini", "Swaziland"])
        ]
        country_ok = any(value and value in scope for value in allowed_countries)
        region_ok = False
        if status == "regional":
            eligible_regions = [
                str(value).lower()
                for value in criteria.get("eligible_regions", ["Africa", "EMEA", "Global", "Worldwide"])
            ]
            region_ok = any(value and value in scope for value in eligible_regions)
        if not country_ok and not region_ok:
            return False, 0.0
    work_mode = item.get("work_mode") or textutils.detect_work_mode(
        item.get("description", ""), item.get("location", "")
    )
    if criteria.get("remote_only") and work_mode != "remote":
        if not any(term in text for term in ("remote", "emea", "europe", "worldwide", "global", "anywhere")):
            return False, 0.0
        if work_mode == "hybrid":
            return False, 0.0
    salary_floor = criteria.get("salary_floor")
    if salary_floor:
        maximum = item.get("salary_max")
        wanted_currency = (criteria.get("salary_currency") or "").upper()
        job_currency = (item.get("currency") or "").upper()
        if (
            maximum is not None
            and float(maximum) < float(salary_floor)
            and (not wanted_currency or not job_currency or wanted_currency == job_currency)
        ):
            return False, 0.0
    wanted_types = [textutils.compact_key(value) for value in criteria.get("employment_types", []) if value]
    job_types = textutils.compact_key(str(item.get("employment_type", "")))
    if wanted_types and job_types and not any(value in job_types for value in wanted_types):
        return False, 0.0
    posted_days = criteria.get("posted_within_days") or 0
    source = str(item.get("source", ""))
    live_ats_board = source.startswith(
        ("greenhouse:", "lever:", "ashby:", "workable:", "recruitee:")
    )
    if posted_days and not live_ats_board:
        age = _posted_age_days(item.get("posted_date"))
        if age is not None and age > int(posted_days):
            return False, 0.0
    if profile_similarity is not None and getattr(profile_similarity, "available", False):
        similarity = float(profile_similarity.score_item(item))
        threshold = float(criteria.get("min_profile_similarity") or 0.075)
        if similarity < threshold:
            return False, 0.0
        score = min(1.0, similarity * 4.0)
        if work_mode == "remote":
            score += 0.12
        if any(region.lower() in text for region in criteria.get("regions", [])):
            score += 0.05
        if any(marker in text for marker in US_ONLY_MARKERS):
            score -= 0.25
        if eligibility.get("status") == "worldwide":
            score += 0.08
        elif eligibility.get("status") in {"country_specific", "regional"}:
            score -= 0.05
        return True, round(max(0.0, min(1.0, score)), 3)
    target_titles = criteria.get("target_titles") or TARGET_TITLES
    relevance = title_relevance(str(item.get("title", "")))
    if target_titles and relevance == 0:
        return False, 0.0
    terms = _match_terms(criteria)
    hits = sum(1 for term in terms if term in text)
    if hits == 0:
        return False, 0.0
    score = min(1.0, hits / max(4, min(len(terms), 12)))
    if work_mode == "remote":
        score += 0.25
    if any(region.lower() in text for region in criteria.get("regions", [])):
        score += 0.15
    if any(marker in text for marker in US_ONLY_MARKERS):
        score -= 0.35
    score += relevance * 0.4
    if eligibility.get("status") == "worldwide":
        score += 0.15
    elif eligibility.get("status") in {"country_specific", "regional"}:
        score -= 0.1
    return True, round(score, 3)


def search_links(criteria: dict) -> list[dict]:
    """User-driven searches for sites that must not be scraped (e.g. LinkedIn)."""
    titles = criteria.get("titles") or criteria.get("keywords") or ["Backend Engineer"]
    query = quote_plus(" ".join(titles[:2]))
    location = quote_plus((criteria.get("locations") or ["Africa"])[0])
    skills = quote_plus(" ".join(criteria.get("skills", [])[:4]))
    note = "Opens in a new tab for you to search and pick listings. AutoApply does not scrape these sites."
    return [
        {
            "name": "LinkedIn Jobs - Africa remote",
            "url": f"https://www.linkedin.com/jobs/search/?keywords={query}&location=Africa&f_WT=2",
            "note": note + " You can copy promising URLs into Bulk import below.",
        },
        {
            "name": "LinkedIn Jobs — worldwide remote",
            "url": f"https://www.linkedin.com/jobs/search/?keywords={query}&f_WT=2",
            "note": note,
        },
        {
            "name": f"LinkedIn Jobs — {criteria.get('locations', ['target'])[0]}",
            "url": f"https://www.linkedin.com/jobs/search/?keywords={query}&location={location}&f_WT=2",
            "note": note,
        },
        {
            "name": "Wellfound (startups, remote)",
            "url": f"https://wellfound.com/jobs?query={query}&remote=true",
            "note": note,
        },
        {
            "name": "Indeed (remote)",
            "url": f"https://www.indeed.com/jobs?q={query}&l=Remote",
            "note": note,
        },
        {
            "name": "Welcome to the Jungle (EMEA)",
            "url": f"https://www.welcometothejungle.com/en/jobs?query={query}&remote=true",
            "note": note,
        },
        {
            "name": "Google Jobs query (remote EMEA)",
            "url": f"https://www.google.com/search?q={query}+remote+jobs+EMEA+{skills}",
            "note": note,
        },
    ]
