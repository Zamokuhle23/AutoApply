from __future__ import annotations

import re

GLOBAL_PATTERNS = [
    r"work from anywhere",
    r"anywhere in the world",
    r"worldwide",
    r"global(?:ly)? remote",
    r"remote (?:worldwide|globally|anywhere)",
    r"open to (?:candidates|applicants) (?:worldwide|globally|anywhere)",
    r"all (?:countries|locations|geographies)",
    r"regardless of (?:location|country|geography)",
    r"fully distributed (?:team|company)",
]

REGION_TERMS = {
    "EMEA": ["emea", "europe, middle east", "europe and africa"],
    "Europe": ["europe", "european union", "eu/eea", "eea", "eurozone"],
    "UK": ["united kingdom", "uk only", "uk-based", "britain"],
    "US": ["united states", "u.s. only", "us only", "usa only", "us-based only"],
    "Canada": ["canada only", "canadian residents"],
    "APAC": ["apac", "asia pacific", "asia-pacific"],
    "LATAM": ["latam", "latin america"],
    "Africa": ["africa only", "african continent"],
    "India": ["india only", "india-based"],
}

RESTRICTION_PATTERNS = [
    r"must (?:be )?(?:live|reside|be based|be located|currently reside) in (?P<place>[^.\n;]{2,120})",
    r"only (?:considering )?(?:candidates|applicants) (?:who are )?(?:based|located|residing) in (?P<place>[^.\n;]{2,120})",
    r"open to (?:candidates|applicants) (?:based |located |residing )?(?:in|from) (?P<place>[^.\n;]{2,120})",
    r"(?:must|candidates must) (?:have|hold) (?:the )?right to work in (?P<place>[^.\n;]{2,120})",
    r"authori[sz]ed to work in (?P<place>[^.\n;]{2,120})",
    r"eligible to work in (?P<place>[^.\n;]{2,120})",
    r"work authori[sz]ation (?:in|for) (?P<place>[^.\n;]{2,120})",
    r"citizens? of (?P<place>[^.\n;]{2,120})",
    r"we can only hire (?:in|within) (?P<place>[^.\n;]{2,120})",
]

TIMEZONE_PATTERNS = [
    r"within \d+\s?(?:hours?|hrs?) of (?:UTC|GMT|CET|CEST|EST|PST|IST)\s?[+-]?\d*",
    r"overlap (?:of )?(?:at least )?\d+\s?(?:hours?|hrs?) with [A-Z]{2,4}",
    r"(?:UTC|GMT|CET|CEST|EST|PST)\s?[+-]\s?\d{1,2}",
    r"time ?zone overlap [^.\n;]{0,100}",
]

SPONSORSHIP_PATTERNS = {
    "no_sponsorship": [
        r"(?:no|not) (?:visa )?sponsorship",
        r"unable to sponsor",
        r"cannot sponsor",
        r"sponsorship (?:is )?not (?:available|offered)",
        r"without sponsorship",
    ],
    "sponsorship_available": [
        r"visa sponsorship (?:is )?(?:available|provided|offered)",
        r"we (?:do |will )?sponsor",
        r"sponsorship available",
    ],
}

IN_PERSON_MARKERS = [
    "work onsite",
    "work on-site",
    "onsite 5",
    "on-site 5",
    "in person",
    "in-person",
    "in the office",
    "office-based",
    "office based",
    "relocate to",
    "relocation required",
    "days per week in the office",
    "hybrid role",
]

STRICT_IN_PERSON_PATTERNS = [
    r"work (?:on-?site|onsite)",
    r"(?:required|must) to work (?:on-?site|onsite)",
    r"on-?site at (?:our|the)",
    r"(?:\d+\s+)?days? (?:per|a) week in (?:the|our) office",
    r"in the office (?:\d+\s+)?days?",
    r"hybrid role",
    r"relocate to",
    r"relocation required",
    r"fully (?:on-?site|onsite)",
    r"work from (?:our|the) .{0,50}office",
]

US_ONLY = [
    "us only",
    "u.s. only",
    "united states only",
    "must be located in the us",
    "must reside in the united states",
    "us-based only",
    "us based only",
    "authorized to work in the us only",
]

COUNTRY_ALIASES = {
    "United States": ["united states", "usa", "u.s.", "u.s.a.", "us", "america"],
    "United Kingdom": ["united kingdom", "uk", "u.k.", "great britain", "britain"],
    "Eswatini": ["eswatini", "swaziland"],
    "Austria": ["austria"],
    "Germany": ["germany", "deutschland"],
    "France": ["france"],
    "Netherlands": ["netherlands", "holland"],
    "Spain": ["spain"],
    "Portugal": ["portugal"],
    "Italy": ["italy"],
    "Ireland": ["ireland"],
    "Poland": ["poland"],
    "Romania": ["romania"],
    "Switzerland": ["switzerland"],
    "Sweden": ["sweden"],
    "Norway": ["norway"],
    "Denmark": ["denmark"],
    "Finland": ["finland"],
    "Belgium": ["belgium"],
    "Czechia": ["czechia", "czech republic"],
    "South Africa": ["south africa"],
    "Kenya": ["kenya"],
    "Nigeria": ["nigeria"],
    "Egypt": ["egypt"],
    "India": ["india"],
    "Canada": ["canada"],
    "Australia": ["australia"],
    "New Zealand": ["new zealand"],
    "Singapore": ["singapore"],
    "Japan": ["japan"],
    "Brazil": ["brazil"],
    "Mexico": ["mexico"],
    "Argentina": ["argentina"],
}


def _countries_from_location(location: str) -> list[str]:
    lowered = (location or "").lower()
    if not lowered or any(
        marker in lowered for marker in ("worldwide", "anywhere", "global", "remote only")
    ):
        return []
    found = []
    for country, aliases in COUNTRY_ALIASES.items():
        for alias in aliases:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", lowered):
                found.append(country)
                break
    return found


def _snippets(text: str, patterns: list[str], limit: int = 4) -> list[str]:
    found: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.I):
            snippet = text[max(0, match.start() - 40) : match.end() + 80]
            snippet = re.sub(r"\s+", " ", snippet).strip()
            if snippet and snippet not in found:
                found.append(snippet)
            if len(found) >= limit:
                return found
    return found


def extract_eligibility(description: str, location: str = "", work_mode: str = "unknown") -> dict:
    """Global remote eligibility with explicit uncertainty (never assume worldwide)."""
    text = f"{location}\n{description or ''}"
    lowered = text.lower()
    evidence = _snippets(text, GLOBAL_PATTERNS, 3)
    location_scope = re.sub(r"\s+", " ", (location or "").strip())
    if re.match(
        r"^(?:remote\s*[-–—]?\s*)?(?:worldwide|anywhere|global)$",
        location_scope,
        re.I,
    ):
        evidence = list(dict.fromkeys([f"{location_scope} remote role", *evidence]))
    restricted_evidence = _snippets(text, RESTRICTION_PATTERNS, 5)
    regions = [region for region, terms in REGION_TERMS.items() if any(term in lowered for term in terms)]
    timezone_evidence = _snippets(text, TIMEZONE_PATTERNS, 3)
    sponsorship = ""
    for status, patterns in SPONSORSHIP_PATTERNS.items():
        if any(re.search(pattern, lowered, re.I) for pattern in patterns):
            sponsorship = status
            break

    countries: list[str] = []
    for pattern in RESTRICTION_PATTERNS:
        for match in re.finditer(pattern, text, re.I):
            place = re.sub(r"\s+", " ", match.group("place")).strip(" .,;:-")
            place = re.split(r"\s+(?:for|to|with|or|and the)\s+", place)[0][:120]
            if place and place.lower() not in {"the role", "this role", "this position", "our team"}:
                countries.append(place)
    countries = list(dict.fromkeys([*countries, *_countries_from_location(location)]))[:6]

    has_global = bool(evidence) and not any(
        marker in lowered for marker in US_ONLY
    )
    in_person_evidence = _snippets(text, IN_PERSON_MARKERS, 4)
    strict_in_person = _snippets(text, STRICT_IN_PERSON_PATTERNS, 4)
    office_only_location = bool(
        re.search(r"\boffice\s*based\b|\bon-?site\b", location or "", re.I)
    ) and not re.search(
        r"home\s*based|remote|worldwide|anywhere|americas|emea|apac", location or "", re.I
    )
    if work_mode in {"on-site", "hybrid"} or strict_in_person or office_only_location:
        status = "not_remote"
    elif countries or restricted_evidence:
        status = "country_specific"
    elif regions and not has_global:
        status = "regional"
    elif has_global:
        status = "worldwide"
    else:
        status = "unknown"

    notes = []
    if has_global and (countries or restricted_evidence):
        notes.append(
            "Listing contains broad remote language but also location/authorization restrictions; "
            "the restriction is treated as authoritative."
        )
    if status == "unknown":
        notes.append("No reliable global or country eligibility statement found. Do not assume worldwide.")
    if sponsorship == "no_sponsorship":
        notes.append("The listing says visa sponsorship is not available.")
    if status == "not_remote":
        notes.append("The role requires on-site or hybrid attendance.")

    return {
        "status": status,
        "countries": countries,
        "regions": regions,
        "timezone_requirements": timezone_evidence,
        "sponsorship": sponsorship,
        "global_evidence": evidence,
        "restriction_evidence": restricted_evidence,
        "in_person_evidence": in_person_evidence,
        "notes": notes,
    }
