from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.db.models import OutreachSettings
from app.services import textutils
from app.services.founder_outreach.schemas import OpportunityProfileUpdate

DEFAULT_CAPABILITIES = [
    "Python engineering and backend development",
    "Machine learning and applied AI",
    "LLM application development",
    "AI agents and agentic workflows",
    "NLP, semantic search, embeddings and RAG",
    "Data pipelines and business-data processing",
    "AI systems architecture and production deployment",
    "AI evaluation, monitoring and reliability",
    "Data governance and responsible AI",
    "Django, FastAPI, PostgreSQL and Redis",
    "Workflow automation and system integration",
]

DEFAULT_PROFILE = {
    "headline": "AI engineer and backend builder",
    "capabilities": DEFAULT_CAPABILITIES,
    "positioning": (
        "I design and ship production AI systems: Python/FastAPI backends, LLM and RAG "
        "features, agent workflows, data pipelines, and evaluation/monitoring."
    ),
    "constraints": [
        "Only use the capabilities listed here.",
        "Never invent employment history, clients, achievements or experience.",
        "Do not describe a company problem unless the approved research supports it.",
    ],
}


def get_opportunity_profile(db: Session) -> dict:
    row = db.get(OutreachSettings, 1)
    stored = {}
    if row and isinstance(row.data, dict):
        stored = row.data.get("opportunity_profile") or {}
    value = dict(DEFAULT_PROFILE)
    if isinstance(stored, dict):
        for key in ("headline", "positioning"):
            if stored.get(key) is not None:
                value[key] = str(stored[key])
        for key in ("capabilities", "constraints"):
            if isinstance(stored.get(key), list):
                value[key] = [str(item) for item in stored[key] if str(item).strip()]
    return value


def save_opportunity_profile(db: Session, payload: OpportunityProfileUpdate) -> dict:
    current = get_opportunity_profile(db)
    values = payload.model_dump(exclude_unset=True)
    if "headline" in values:
        current["headline"] = textutils.normalize_ws(values["headline"] or "")[:300]
    if "positioning" in values:
        current["positioning"] = textutils.normalize_ws(values["positioning"] or "")[:4000]
    if "capabilities" in values:
        seen = set()
        capabilities = []
        for item in values["capabilities"] or []:
            value = textutils.normalize_ws(item)[:300]
            key = value.lower()
            if value and key not in seen:
                seen.add(key)
                capabilities.append(value)
        current["capabilities"] = capabilities
    if "constraints" in values:
        seen = set()
        constraints = []
        for item in values["constraints"] or []:
            value = textutils.normalize_ws(item)[:500]
            key = value.lower()
            if value and key not in seen:
                seen.add(key)
                constraints.append(value)
        current["constraints"] = constraints
    row = db.get(OutreachSettings, 1)
    data = dict(row.data or {}) if row else {}
    data["opportunity_profile"] = current
    if row is None:
        db.add(OutreachSettings(id=1, data=data))
    else:
        row.data = data
    db.commit()
    return get_opportunity_profile(db)


def profile_for_prompt(profile: dict) -> str:
    return json.dumps(profile, ensure_ascii=False)
