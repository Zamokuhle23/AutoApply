from __future__ import annotations

from app.schemas.document import DocumentContent, GeneratedExperience
from app.services.documents.grounding import validate_content
from app.schemas.profile import ProfileData, SkillItem
from tests.conftest import create_job, create_profile, profile_payload


def generate(client, job_id: int, kinds=None) -> list[dict]:
    response = client.post(
        "/api/documents/generate",
        json={"job_id": job_id, "kinds": kinds or ["cv", "cover_letter", "answers"]},
    )
    assert response.status_code == 201, response.text
    return response.json()["documents"]


def test_generation_creates_drafts_without_touching_master_profile(client):
    create_profile(client)
    before = client.get("/api/profile").json()["data"]
    job = create_job(client)
    documents = generate(client, job["id"])
    assert len(documents) == 3
    kinds = {document["kind"] for document in documents}
    assert kinds == {"cv", "cover_letter", "answers"}
    for document in documents:
        assert document["status"] == "draft"
        assert document["version"] == 1
        assert document["has_docx"] is True
        assert document["has_pdf"] is True
        assert document["text"].strip()
    after = client.get("/api/profile").json()["data"]
    assert before == after
    cv = next(document for document in documents if document["kind"] == "cv")
    assert any(skill == "Python" for skill in cv["content"]["skills"])
    assert cv["content"]["experience"][0]["employer"] == "Acme Systems"


def test_ai_cover_letter_includes_about_me(monkeypatch, client):
    from app.services.documents import generator

    create_profile(client, cover_letter_context="I maintain an open-source data tool.")
    job = create_job(client)
    seen = {}

    class FakeProvider:
        name = "fake"
        model = "fake-1"

    class FakeRouter:
        def __init__(self, db):
            pass

        def available(self, task):
            return True

        async def generate_text(self, task, messages, temperature=0.25):
            seen["prompt"] = messages[1]["content"]
            return "Dear Hiring Manager,\n\nI build reliable Python services.", FakeProvider()

    monkeypatch.setattr(generator, "AIRouter", FakeRouter)
    documents = generate(client, job["id"], ["cover_letter"])
    assert "open-source data tool" in seen["prompt"]
    assert documents[0]["content"]["cover_letter"]

def test_docx_and_pdf_download(client):
    create_profile(client)
    job = create_job(client)
    documents = generate(client, job["id"], ["cv"])
    document_id = documents[0]["id"]

    docx = client.get(f"/api/documents/{document_id}/download?format=docx")
    assert docx.status_code == 200
    assert docx.content.startswith(b"PK")
    assert "wordprocessingml" in docx.headers["content-type"]

    pdf = client.get(f"/api/documents/{document_id}/download?format=pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")

    bad = client.get(f"/api/documents/{document_id}/download?format=exe")
    assert bad.status_code in {400, 422}


def test_version_history_and_regeneration(client):
    create_profile(client)
    job = create_job(client)
    first = generate(client, job["id"], ["cv"])[0]
    client.post(f"/api/documents/{first['id']}/approve")
    second = client.post(f"/api/documents/{first['id']}/regenerate")
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2
    assert second.json()["id"] != first["id"]
    docs = client.get(f"/api/documents?job_id={job['id']}").json()
    cv_docs = [document for document in docs if document["kind"] == "cv"]
    assert sorted(document["version"] for document in cv_docs) == [1, 2]
    assert any(document["status"] == "approved" for document in cv_docs)


def test_application_requires_approved_documents(client):
    create_profile(client)
    job = create_job(client)
    documents = generate(client, job["id"], ["cv", "cover_letter"])

    blocked = client.post(
        "/api/applications",
        json={"job_id": job["id"], "document_ids": [documents[0]["id"]]},
    )
    assert blocked.status_code == 409, blocked.text

    for document in documents:
        approved = client.post(f"/api/documents/{document['id']}/approve")
        assert approved.status_code == 200, approved.text

    created = client.post(
        "/api/applications",
        json={"job_id": job["id"], "document_ids": [document["id"] for document in documents]},
    )
    assert created.status_code == 201, created.text
    application = created.json()
    assert len(application["documents"]) == 2
    assert application["document_labels"]
    assert application["status"] == "application_started"


def test_submission_status_requires_explicit_confirmation(client):
    create_profile(client)
    job = create_job(client)
    application = client.post("/api/applications", json={"job_id": job["id"]}).json()

    unconfirmed = client.patch(
        f"/api/applications/{application['id']}", json={"status": "submitted"}
    )
    assert unconfirmed.status_code == 409

    confirmed = client.patch(
        f"/api/applications/{application['id']}",
        json={"status": "submitted", "confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["applied_at"]
    assert body["submission_confirmed_at"]
    assert body["events"][-1]["status"] == "submitted"


def test_grounding_rejects_invented_facts():
    data = ProfileData.model_validate(profile_payload())
    content = DocumentContent(
        summary="Backend engineer.",
        skills=["Python", "Quantum Computing", "Kubernetes"],
        experience=[
            GeneratedExperience(
                employer="Made Up Corp",
                title="CTO",
                start_date="2020",
                end_date="2024",
                bullets=["Led a team of 40 engineers"],
            ),
            GeneratedExperience(
                employer="Acme Systems",
                title="Backend Engineer",
                start_date="2019-01",
                end_date="2024-06",
                bullets=[
                    "Built FastAPI services",
                    "Increased revenue by 250 percent with a new platform",
                ],
            ),
        ],
        education=["PhD in Physics, MIT"],
        certifications=["AWS Certified Solutions Architect"],
        cover_letter="I led a team of 99 engineers and raised $10M.",
        answers=[],
    )
    cleaned, issues = validate_content(content, data)
    assert [item.employer for item in cleaned.experience] == ["Acme Systems"]
    assert cleaned.skills == ["Python"]

    data.skills = [
        SkillItem(name="Large Language Models (LLMs) and LLM API integration", source="imported_cv"),
        SkillItem(name="NLP and intelligent information extraction", source="imported_cv"),
    ]
    long_phrase = DocumentContent(
        summary="Backend engineer.",
        skills=["LLM API integration", "NLP and information extraction"],
    )
    kept, long_issues = validate_content(long_phrase, data)
    assert set(kept.skills) == {"LLM API integration", "NLP and information extraction"}
    assert not any("unsupported skill" in issue.lower() for issue in long_issues)
    assert cleaned.education == []
    assert cleaned.certifications == []
    assert cleaned.experience[0].bullets == ["Built FastAPI services"]
    text = " ".join(issues).lower()
    assert "not found in profile" in text
    assert "unverified number" in text
    assert "unsupported skill" in text


def test_unverified_profile_blocks_generation(client):
    create_profile(client, verified=False)
    job = create_job(client)
    response = client.post(
        "/api/documents/generate", json={"job_id": job["id"], "kinds": ["cv"]}
    )
    assert response.status_code == 422
    assert "verify" in response.json()["detail"].lower()


def test_answers_need_confirmation_before_approval(client):
    create_profile(client)
    job = create_job(client)
    answers = generate(client, job["id"], ["answers"])[0]
    assert answers["content"]["answers"]
    assert all(answer["needs_confirmation"] for answer in answers["content"]["answers"])
    blocked = client.post(f"/api/documents/{answers['id']}/approve")
    assert blocked.status_code == 422

    edited_content = answers["content"]
    edited_content["answers"] = [
        {
            "question": edited_content["answers"][0]["question"],
            "answer": "I have not used Kubernetes in production, so I would need to grow into it.",
            "needs_confirmation": False,
            "source": "profile",
        }
    ]
    edited = client.patch(
        f"/api/documents/{answers['id']}",
        json={"content": edited_content, "change_summary": "User answered the question."},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "draft"
    approved = client.post(f"/api/documents/{answers['id']}/approve")
    assert approved.status_code == 200, approved.text


def test_contact_details_are_not_flagged_as_fabrication():
    data = ProfileData.model_validate(profile_payload())
    content = DocumentContent(
        cover_letter=(
            "Dear Hiring Manager,\n\nI am applying for the role.\n"
            f"Contact: {data.email} | {data.phone} | {data.linkedin}"
        )
    )
    cleaned, issues = validate_content(content, data)
    assert not any("Unverified number" in issue for issue in issues)
    assert cleaned.cover_letter


def test_gap_listing_cover_letter_flagged():
    data = ProfileData.model_validate(profile_payload())
    content = DocumentContent(
        cover_letter=(
            "I am applying. However, Docker is not documented in my profile and I have not "
            "used Kubernetes in production."
        )
    )
    _, issues = validate_content(content, data)
    assert any("missing requirements" in issue.lower() for issue in issues)


def test_application_facts_are_used_for_answers(client):
    create_profile(
        client,
        application_facts=[
            {
                "key": "visa_sponsorship",
                "label": "Do you require visa sponsorship?",
                "value": "No, I do not require sponsorship.",
                "source": "imported_file",
            }
        ],
    )
    job = create_job(client)
    documents = generate(client, job["id"], ["answers"])[0]
    answers = documents["content"]["answers"]
    assert answers
    sponsorship = next(
        (a for a in answers if "sponsor" in a["question"].lower()), None
    )
    if sponsorship is not None:
        assert "do not require" in sponsorship["answer"].lower()
        assert sponsorship["needs_confirmation"] is False


def test_profile_merge_preserves_verified_facts_and_adds_new():
    from app.services.profile_service import merge_profiles
    from app.schemas.profile import ApplicationFact, SkillItem

    existing = ProfileData(
        full_name="Existing Name",
        skills=[SkillItem(name="Python", source="user")],
        application_facts=[ApplicationFact(key="visa", label="Visa", value="No")],
    )
    incoming = ProfileData(
        full_name="Different Name",
        skills=[SkillItem(name="python"), SkillItem(name="Docker", source="imported_file")],
        application_facts=[
            ApplicationFact(key="visa", label="Visa", value="No"),
            ApplicationFact(key="notice", label="Notice period", value="4 weeks"),
        ],
    )
    merged = merge_profiles(existing, incoming)
    assert merged.full_name == "Existing Name"
    assert [skill.name for skill in merged.skills] == ["Python", "Docker"]
    assert {fact.key for fact in merged.application_facts} == {"visa", "notice"}


def test_about_me_upload_merges_and_sets_cover_letter_context(client):
    create_profile(client)
    before = client.get("/api/profile").json()["data"]
    about_me = (
        "I am an AI engineer who enjoys turning prototypes into reliable production services. "
        "I have led small teams and care about clear documentation and practical delivery. "
        "I do not require visa sponsorship."
    )
    response = client.post(
        "/api/profile/import-about-me?use_ai=false",
        files={"file": ("about-me.md", about_me.encode(), "text/markdown")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verified"] is False
    assert about_me in body["data"]["cover_letter_context"]
    assert body["data"]["full_name"] == before["full_name"]
    assert len(body["data"]["skills"]) >= len(before["skills"])
