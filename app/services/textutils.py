from __future__ import annotations

import re

SKILL_ALIASES: dict[str, list[str]] = {
    "Python": ["python"],
    "JavaScript": ["javascript", "js"],
    "TypeScript": ["typescript", "ts"],
    "React": ["react", "react.js", "reactjs"],
    "Next.js": ["next.js", "nextjs"],
    "Node.js": ["node.js", "nodejs", "node"],
    "Vue": ["vue", "vue.js", "vuejs"],
    "Angular": ["angular"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3", "sass", "scss"],
    "Tailwind": ["tailwind", "tailwindcss"],
    "SQL": ["sql"],
    "PostgreSQL": ["postgresql", "postgres"],
    "MySQL": ["mysql", "mariadb"],
    "SQLite": ["sqlite"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "opensearch"],
    "AWS": ["aws", "amazon web services"],
    "Azure": ["azure"],
    "GCP": ["gcp", "google cloud"],
    "Docker": ["docker", "containers"],
    "Kubernetes": ["kubernetes", "k8s"],
    "Terraform": ["terraform"],
    "Ansible": ["ansible"],
    "Jenkins": ["jenkins"],
    "GitHub Actions": ["github actions"],
    "GitLab CI": ["gitlab ci", "gitlab-ci"],
    "CI/CD": ["ci/cd", "cicd", "continuous integration", "continuous delivery"],
    "Linux": ["linux", "unix"],
    "FastAPI": ["fastapi"],
    "Django": ["django"],
    "Flask": ["flask"],
    "Spring": ["spring boot", "spring"],
    ".NET": [".net", "dotnet", "asp.net"],
    "C#": ["c#", "csharp"],
    "Java": ["java"],
    "Kotlin": ["kotlin"],
    "Swift": ["swift"],
    "Go": ["golang", "go lang"],
    "Rust": ["rust"],
    "Ruby": ["ruby"],
    "Rails": ["rails", "ruby on rails"],
    "PHP": ["php"],
    "Laravel": ["laravel"],
    "C++": ["c++", "cpp"],
    "Scala": ["scala"],
    "MATLAB": ["matlab"],
    "pandas": ["pandas"],
    "NumPy": ["numpy"],
    "scikit-learn": ["scikit-learn", "sklearn"],
    "PyTorch": ["pytorch"],
    "TensorFlow": ["tensorflow"],
    "Keras": ["keras"],
    "Spark": ["spark", "pyspark"],
    "Hadoop": ["hadoop"],
    "Kafka": ["kafka"],
    "Airflow": ["airflow"],
    "dbt": ["dbt"],
    "Snowflake": ["snowflake"],
    "Databricks": ["databricks"],
    "Tableau": ["tableau"],
    "Power BI": ["power bi", "powerbi"],
    "Looker": ["looker"],
    "Excel": ["excel", "spreadsheets"],
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning"],
    "NLP": ["nlp", "natural language processing"],
    "Computer Vision": ["computer vision"],
    "LLM": ["llm", "large language model", "generative ai", "genai"],
    "REST": ["rest", "restful", "rest api"],
    "GraphQL": ["graphql"],
    "gRPC": ["grpc"],
    "Microservices": ["microservices", "micro-services"],
    "Playwright": ["playwright"],
    "Selenium": ["selenium"],
    "Cypress": ["cypress"],
    "Jest": ["jest"],
    "pytest": ["pytest"],
    "Git": ["git"],
    "Agile": ["agile"],
    "Scrum": ["scrum"],
    "Jira": ["jira"],
    "Confluence": ["confluence"],
    "Figma": ["figma"],
    "Salesforce": ["salesforce"],
    "SAP": ["sap"],
    "Oracle": ["oracle"],
    "Nginx": ["nginx"],
    "RabbitMQ": ["rabbitmq"],
    "Celery": ["celery"],
    "WebSockets": ["websocket", "websockets"],
    "OAuth": ["oauth"],
    "SAML": ["saml"],
    "JWT": ["jwt"],
    "TDD": ["tdd", "test-driven"],
    "DevOps": ["devops"],
    "Accessibility": ["accessibility", "wcag", "a11y"],
    "System Design": ["system design", "distributed systems"],
    "Data Analysis": ["data analysis", "analytics"],
    "Project Management": ["project management"],
    "Customer Support": ["customer support", "customer service"],
    "Sales": ["sales"],
    "Marketing": ["marketing"],
    "Accounting": ["accounting"],
    "Recruiting": ["recruiting", "talent acquisition"],
}

_SKILL_PATTERNS: list[tuple[str, re.Pattern]] = []
for _canonical, _aliases in SKILL_ALIASES.items():
    _parts = []
    for _alias in sorted(set(_aliases + [_canonical.lower()]), key=len, reverse=True):
        escaped = re.escape(_alias)
        _parts.append(rf"(?<![A-Za-z0-9_+#.]){escaped}(?![A-Za-z0-9_+#])")
    _SKILL_PATTERNS.append((_canonical, re.compile("|".join(_parts), re.IGNORECASE)))

SENIORITY_ORDER = ["intern", "junior", "mid", "senior", "staff", "principal", "lead", "manager", "director", "vp"]

STOPWORDS = {
    "and", "or", "the", "a", "an", "to", "of", "in", "for", "with", "on", "at", "is", "are",
    "be", "as", "by", "from", "that", "this", "you", "your", "we", "our", "will", "must",
    "should", "can", "have", "has", "experience", "experienced", "strong", "ability", "work",
    "working", "knowledge", "understanding", "skills", "years", "year", "plus", "etc", "using",
    "required", "requirements", "preferred", "responsibilities", "role", "team", "job",
}

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def normalize_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def compact_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def extract_skills(text: str) -> list[str]:
    found: list[str] = []
    for canonical, pattern in _SKILL_PATTERNS:
        if pattern.search(text or ""):
            found.append(canonical)
    return sorted(set(found))


def detect_seniority(text: str) -> str:
    lowered = (text or "").lower()
    title_line = lowered.splitlines()[0] if lowered.splitlines() else lowered
    for level in reversed(SENIORITY_ORDER):
        if re.search(rf"\b{level}\b", title_line):
            return level
    for level in ("intern", "junior", "senior", "staff", "principal", "lead", "director", "vp", "manager"):
        if re.search(rf"\b{level}\b", lowered[:600]):
            return level
    return "mid"


def seniority_rank(level: str) -> int:
    level = (level or "mid").lower()
    return SENIORITY_ORDER.index(level) if level in SENIORITY_ORDER else 2


def detect_work_mode(text: str, location: str = "") -> str:
    haystack = f"{location} {text or ''}".lower()
    if re.search(r"\bremote\b|\bwork from home\b|\bdistributed team\b", haystack):
        if re.search(r"\bhybrid\b", haystack):
            return "hybrid"
        return "remote"
    if re.search(r"\bhybrid\b", haystack):
        return "hybrid"
    if re.search(r"\bon[- ]site\b|\bin[- ]office\b", haystack):
        return "on-site"
    return "unknown"


_SALARY_RANGE = re.compile(
    r"(?P<cur>[$€£₹¥])\s?(?P<min>\d{2,3}(?:[,\s]\d{3})*(?:\.\d+)?\s?[kK]?)"
    r"\s?(?:-|–|—|to)\s?(?P<cur2>[$€£₹¥])?\s?(?P<max>\d{2,3}(?:[,\s]\d{3})*(?:\.\d+)?\s?[kK]?)"
)
_SALARY_SINGLE = re.compile(
    r"(?P<cur>[$€£₹¥])\s?(?P<val>\d{2,3}(?:[,\s]\d{3})*(?:\.\d+)?\s?[kK]?)"
)


def _to_number(raw: str) -> float | None:
    value = raw.replace(",", "").replace(" ", "").strip().lower()
    multiplier = 1.0
    if value.endswith("k"):
        multiplier = 1000.0
        value = value[:-1]
    try:
        return float(value) * multiplier
    except ValueError:
        return None


def parse_salary(text: str) -> tuple[float | None, float | None, str]:
    match = _SALARY_RANGE.search(text or "")
    if match:
        currency = CURRENCY_SYMBOLS.get(match.group("cur"), "")
        low = _to_number(match.group("min"))
        high = _to_number(match.group("max"))
        if low and high and high < low:
            low, high = high, low
        return low, high, currency
    match = _SALARY_SINGLE.search(text or "")
    if match:
        return _to_number(match.group("val")), None, CURRENCY_SYMBOLS.get(match.group("cur"), "")
    return None, None, ""


_YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|–|to)?\s*(\d{1,2})?\s*(?:years?|yrs?)", re.IGNORECASE)


def parse_min_years(text: str) -> float | None:
    values: list[float] = []
    for match in _YEARS_RE.finditer(text or ""):
        values.append(float(match.group(1)))
    return min(values) if values else None


def bullets(text: str) -> list[str]:
    items: list[str] = []
    for line in (text or "").splitlines():
        cleaned = line.strip()
        if not cleaned:
            continue
        if re.match(r"^([-*•·▪◦]|\d+[.)])\s+", cleaned):
            items.append(re.sub(r"^([-*•·▪◦]|\d+[.)])\s+", "", cleaned).strip())
        elif cleaned.endswith(".") and len(cleaned) > 40:
            items.append(cleaned)
    return [item for item in dict.fromkeys(items) if item]


SECTION_HEADERS = {
    "requirements": {
        "requirements", "required", "qualifications", "must have", "what you'll need",
        "what we are looking for", "who you are", "minimum qualifications", "basic qualifications",
    },
    "preferred": {
        "preferred", "nice to have", "preferred qualifications", "bonus", "desirable",
        "additional qualifications",
    },
    "responsibilities": {
        "responsibilities", "what you'll do", "the role", "duties", "about the role",
        "day to day", "your responsibilities",
    },
    "benefits": {"benefits", "perks", "what we offer", "compensation", "why join us"},
    "about": {"about us", "about the company", "company", "who we are"},
}


def split_sections(text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {key: [] for key in SECTION_HEADERS}
    result["other"] = []
    current = "other"
    for line in (text or "").splitlines():
        stripped = line.strip().strip(":").lower()
        header_hit = None
        for key, headers in SECTION_HEADERS.items():
            if stripped in headers or (len(stripped) < 60 and any(stripped.startswith(h) for h in headers)):
                header_hit = key
                break
        if header_hit:
            current = header_hit
            continue
        if line.strip():
            result[current].append(line.strip())
    return result


def keyword_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9+#.]{2,}", (text or "").lower())
        if token not in STOPWORDS and len(token) > 2
    }


def coverage(requirement: str, evidence: str) -> float:
    """Deterministic overlap between a requirement and profile evidence text."""
    req_tokens = keyword_tokens(requirement)
    if not req_tokens:
        return 0.0
    evidence_text = (evidence or "").lower()
    hits = sum(1 for token in req_tokens if token in evidence_text)
    return hits / len(req_tokens)
