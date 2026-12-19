from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEST_ROOT = Path(tempfile.mkdtemp(prefix="autoapply-tests-"))

os.environ["AUTOAPPLY_DATABASE_URL"] = f"sqlite:///{(TEST_ROOT / 'test.db').as_posix()}"
os.environ["AUTOAPPLY_DATA_DIR"] = str(TEST_ROOT)
os.environ["AUTOAPPLY_SECRETS_FILE"] = str(TEST_ROOT / "secrets.json")
os.environ["AUTOAPPLY_ENABLE_SCHEDULER"] = "false"
os.environ["AUTOAPPLY_ALLOW_REMOTE_AI"] = "true"
os.environ["AUTOAPPLY_LOCAL_ONLY"] = "false"
os.environ["AUTOAPPLY_LOG_LEVEL"] = "ERROR"
os.environ["AUTOAPPLY_DISCOVERY_MIN_INTERVAL"] = "0"
os.environ["AUTOAPPLY_DISCOVERY_JITTER"] = "0"
os.environ["AUTOAPPLY_ENABLE_ROUTE_RESOLUTION"] = "false"
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"

import pytest
from fastapi.testclient import TestClient

from app.core.security import secret_store
from app.db.session import Base, SessionLocal, engine
from app.main import app


@pytest.fixture(autouse=True)
def fresh_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    secret_store._memory.clear()
    secrets_file = Path(os.environ["AUTOAPPLY_SECRETS_FILE"])
    if secrets_file.exists():
        secrets_file.unlink()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def profile_payload(**overrides) -> dict:
    data = {
        "full_name": "Ada Example",
        "email": "ada@example.com",
        "phone": "+1 555 0100",
        "location": "Berlin, Germany",
        "linkedin": "https://linkedin.com/in/ada",
        "github": "https://github.com/ada",
        "headline": "Backend engineer focused on reliable APIs",
        "summary": "Backend engineer with experience building Python APIs and data pipelines.",
        "work_authorization": "Authorized to work in the EU",
        "salary_expectation": "",
        "years_experience": None,
        "skills": [
            {"name": "Python", "level": "advanced", "evidence": "6 years building APIs", "source": "user"},
            {"name": "FastAPI", "level": "advanced", "evidence": "Primary framework at Acme", "source": "user"},
            {"name": "PostgreSQL", "level": "intermediate", "evidence": "Production schema design", "source": "user"},
            {"name": "Docker", "level": "intermediate", "evidence": "Containerised services", "source": "user"},
        ],
        "experience": [
            {
                "employer": "Acme Systems",
                "title": "Backend Engineer",
                "start_date": "2019-01",
                "end_date": "2024-06",
                "location": "Berlin",
                "responsibilities": [
                    "Built FastAPI services for internal logistics tools",
                    "Designed PostgreSQL schemas and migrations",
                ],
                "achievements": ["Reduced API latency by 35 percent (measured internally)"],
                "source": "user",
            }
        ],
        "education": [
            {
                "institution": "Technical University of Berlin",
                "degree": "BSc",
                "field": "Computer Science",
                "start_date": "2014",
                "end_date": "2018",
                "source": "user",
            }
        ],
        "certifications": [],
        "projects": [],
        "languages": [{"name": "English", "level": "fluent", "source": "user"}],
        "preferences": {
            "target_titles": ["Backend Engineer"],
            "target_locations": ["Berlin"],
            "work_modes": ["remote", "hybrid"],
            "employment_types": ["full-time"],
            "min_salary": 70000,
            "currency": "EUR",
            "willing_to_relocate": False,
            "notice_period": "4 weeks",
        },
    }
    data.update(overrides)
    return data


def create_profile(client: TestClient, *, verified: bool = True, **overrides) -> dict:
    response = client.put(
        "/api/profile",
        json={"data": profile_payload(**overrides), "verified": verified},
    )
    assert response.status_code == 200, response.text
    return response.json()


DESCRIPTION = """Senior Backend Engineer - Acme Logistics

We are hiring a backend engineer to build reliable services.

Requirements:
- 5+ years of professional experience with Python
- Strong experience with FastAPI and PostgreSQL
- Experience with Docker and CI/CD
- Bachelor's degree in Computer Science or equivalent
- Must be authorized to work in the EU

Nice to have:
- Kubernetes experience
- Terraform experience

Responsibilities:
- Design and build APIs with FastAPI
- Own PostgreSQL data models and migrations
- Collaborate with product teams

Do you have production Kubernetes experience? Please describe a project.
"""


def create_job(client: TestClient, **overrides) -> dict:
    payload = {
        "title": "Senior Backend Engineer",
        "company": "Acme Logistics",
        "location": "Berlin, Germany",
        "work_mode": "hybrid",
        "employment_type": "Full-time",
        "description": DESCRIPTION,
        "application_url": "https://example.com/jobs/backend-1",
    }
    payload.update(overrides)
    response = client.post("/api/jobs?parse=true", json=payload)
    assert response.status_code == 201, response.text
    return response.json()
