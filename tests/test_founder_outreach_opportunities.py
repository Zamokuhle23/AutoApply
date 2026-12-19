from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.errors import ProviderError, ValidationFailure
from app.db.models import (
    OpportunityMatch,
    OutreachCampaign,
    Startup,
    StartupResearch,
)
from app.services.founder_outreach import opportunity_matching
from app.services.founder_outreach.opportunity_scoring import score_opportunity
from app.services.founder_outreach.schemas import (
    OpportunityCandidate,
    OpportunityExtraction,
)


def candidate(
    title: str = "Lead qualification and enrichment workflow",
    *,
    evidence_ids: list[str] | None = None,
    business: int = 85,
    impact: int = 80,
    feasibility: int = 80,
    skill: str = "Python, LLM applications and RAG",
    context: str = (
        "The site describes an AI platform for B2B sales teams that automates "
        "prospect research and lead qualification."
    ),
    contribution: str = (
        "Build a Python service that enriches inbound companies, scores fit against "
        "the customer profile, and routes qualified leads with an LLM-generated brief."
    ),
) -> OpportunityCandidate:
    return OpportunityCandidate(
        title=title,
        business_area="Sales and revenue enablement",
        observed_context=context,
        opportunity="Qualify and enrich inbound leads before the sales team reviews them.",
        proposed_contribution=contribution,
        expected_outcome="Less manual prospect research and faster prioritisation of qualified leads.",
        why_skills_relevant="Python services, LLM integration and retrieval match the product workflow.",
        relevant_skills=[skill],
        evidence_ids=evidence_ids if evidence_ids is not None else ["E1", "E2"],
        assumptions=["The team currently enriches leads manually."],
        unknowns=["Current lead volume and conversion workflow are not public."],
        introduction_angle="Ask how the sales team currently triages inbound demo requests.",
        business_relevance=business,
        potential_business_impact=impact,
        technical_feasibility=feasibility,
        confidence=0.8,
    )


def evidence_records() -> list[dict]:
    return [
        {
            "id": "E1",
            "url": "https://acme.example/",
            "page_title": "Acme AI",
            "quote": "Acme AI builds AI agents for sales teams.",
            "retrieved_at": "2026-11-21T12:00:00+00:00",
            "content_hash": "hash1",
            "confidence": 0.9,
            "verified": True,
        },
        {
            "id": "E2",
            "url": "https://acme.example/product",
            "page_title": "Product",
            "quote": "Our platform automates prospect research and lead qualification.",
            "retrieved_at": "2026-11-21T12:00:00+00:00",
            "content_hash": "hash2",
            "confidence": 0.8,
            "verified": True,
        },
    ]


def make_startup(db, name: str = "Acme AI", campaign: OutreachCampaign | None = None) -> Startup:
    if campaign is None:
        campaign = OutreachCampaign(name="Opportunity campaign", auto_send=False)
        db.add(campaign)
        db.flush()
    startup = Startup(
        campaign_id=campaign.id,
        name=name,
        normalized_name=name.lower(),
        website=f"https://{name.lower().replace(' ', '-')}.example",
        normalized_domain=f"{name.lower().replace(' ', '-')}.example",
        dedupe_key=f"name:{name.lower()}",
    )
    db.add(startup)
    db.commit()
    db.refresh(startup)
    return startup


def make_research(
    db,
    startup: Startup,
    *,
    approved: bool = True,
    evidence: list[dict] | None = None,
) -> StartupResearch:
    research = StartupResearch(
        startup_id=startup.id,
        status="completed",
        review_status="approved" if approved else "draft",
        page_count=2,
        pages=[],
        source_urls=["https://acme.example/"],
        evidence=evidence or evidence_records(),
        findings={
            "description": "AI agents for sales teams.",
            "products": ["AI sales agents"],
            "industries": ["B2B SaaS"],
            "verified_facts": [{"value": "AI agents for sales teams"}],
            "inferences": [{"value": "B2B sales teams"}],
            "unknowns": ["customers"],
        },
        description="AI agents for sales teams.",
        products=["AI sales agents"],
        customers="B2B sales teams",
        industry="B2B SaaS",
        business_model="B2B SaaS",
        value_proposition="Automate prospect research and lead qualification.",
        technologies=["LLM", "RAG"],
        confidence=0.85,
    )
    db.add(research)
    db.commit()
    db.refresh(research)
    startup.research_status = "completed"
    db.commit()
    return research


class FakeProvider:
    name = "MockProvider"
    model = "mock-opportunity-model"


class FakeRouter:
    extraction: OpportunityExtraction | None = None
    fail = False
    calls = 0

    def __init__(self, db):
        self.db = db

    def available(self, task: str) -> bool:
        return True

    async def generate_structured(self, task, messages, schema, **kwargs):
        FakeRouter.calls += 1
        if FakeRouter.fail:
            raise ProviderError("mock provider unavailable")
        return FakeRouter.extraction or OpportunityExtraction(), FakeProvider()


def test_score_rejects_high_feasibility_without_evidence():
    startup = SimpleNamespace(id=1)
    research = SimpleNamespace(
        findings={
            "description": "AI sales agents for B2B teams.",
            "products": ["AI sales agents"],
            "industries": ["SaaS"],
        },
        evidence=[],
        startup_id=1,
    )
    profile = {
        "capabilities": [
            "Python engineering and backend development",
            "LLM application development",
            "AI agents and agentic workflows",
        ]
    }
    weak = candidate(evidence_ids=[], business=95, impact=95, feasibility=100)
    scores = score_opportunity(weak, research, profile)
    assert scores["evidence_strength"] == 0
    assert scores["overall_score"] <= 35
    assert scores["needs_review"] is True
    assert "No valid supporting evidence" in " ".join(scores["review_reasons"])


def test_scoring_is_transparent_and_specific():
    research = SimpleNamespace(
        findings={
            "description": "AI agents for B2B sales teams that enrich leads.",
            "products": ["lead qualification agents"],
            "industries": ["B2B SaaS"],
            "verified_facts": [],
            "inferences": [],
            "unknowns": [],
        },
        evidence=evidence_records(),
        startup_id=1,
    )
    profile = {
        "capabilities": [
            "Python engineering and backend development",
            "LLM application development",
            "RAG and embeddings",
            "AI systems architecture and production deployment",
        ]
    }
    scored = score_opportunity(candidate(), research, profile)
    assert scored["evidence_strength"] >= 70
    assert scored["capability_alignment"] >= 60
    assert scored["overall_score"] >= 65
    assert scored["needs_review"] is False
    assert set(scored["weights"]) == {
        "business_relevance",
        "evidence_strength",
        "technical_feasibility",
        "capability_alignment",
        "potential_impact",
        "specificity",
    }
    assert scored["evidence"][0]["url"] == "https://acme.example/"


def test_generate_ranks_primary_and_marks_generic_low_evidence(db, monkeypatch):
    startup = make_startup(db)
    research = make_research(db, startup)
    generic = candidate(
        title="AI could help improve your business",
        evidence_ids=[],
        business=85,
        impact=85,
        feasibility=100,
        context="",
        contribution="Generic AI improvement.",
    )
    FakeRouter.extraction = OpportunityExtraction(
        opportunities=[generic, candidate()],
        no_strong_match=False,
    )
    FakeRouter.fail = False
    FakeRouter.calls = 0
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)

    result = asyncio.run(
        opportunity_matching.generate_opportunities(db, startup, force=True)
    )
    assert result["status"] == "completed"
    rows = db.scalars(
        select(OpportunityMatch)
        .where(OpportunityMatch.startup_id == startup.id)
        .order_by(OpportunityMatch.rank)
    ).all()
    assert len(rows) == 2
    assert rows[0].is_primary is True
    assert rows[0].status == "draft"
    assert rows[0].overall_score >= 55
    assert rows[0].evidence[0]["url"] == "https://acme.example/"
    assert rows[1].status == "needs_review"
    assert rows[1].overall_score < 55
    assert rows[0].research_id == research.id


def test_no_strong_match_does_not_force_an_opportunity(db, monkeypatch):
    startup = make_startup(db, name="No Match Co")
    make_research(db, startup)
    FakeRouter.extraction = OpportunityExtraction(
        opportunities=[], no_strong_match=True, notes="No credible technical opportunity."
    )
    FakeRouter.fail = False
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)

    result = asyncio.run(
        opportunity_matching.generate_opportunities(db, startup, force=True)
    )
    assert result["status"] == "no_strong_match"
    assert result["opportunities"] == []
    assert startup.opportunity_status == "no_strong_match"


def test_unapproved_research_is_rejected(db):
    startup = make_startup(db, name="Unapproved Co")
    make_research(db, startup, approved=False)
    with pytest.raises(ValidationFailure):
        asyncio.run(
            opportunity_matching.generate_opportunities(db, startup, force=True)
        )


def test_duplicate_campaign_opportunity_is_flagged(db, monkeypatch):
    campaign = OutreachCampaign(name="Shared campaign", auto_send=False)
    db.add(campaign)
    db.flush()
    first = make_startup(db, name="First Co", campaign=campaign)
    second = make_startup(db, name="Second Co", campaign=campaign)
    make_research(db, first)
    make_research(db, second)
    existing = OpportunityMatch(
        startup_id=first.id,
        research_id=db.scalar(
            select(StartupResearch).where(StartupResearch.startup_id == first.id)
        ).id,
        title="Lead qualification and enrichment workflow",
        business_area="Sales and revenue enablement",
        business_problem="AI sales agents for B2B teams",
        proposed_contribution=(
            "Build a Python service that enriches inbound companies, scores fit against "
            "the customer profile, and routes qualified leads with an LLM-generated brief."
        ),
        expected_outcome="Faster qualification.",
        evidence=evidence_records(),
        overall_score=80,
        status="approved",
        is_primary=True,
        rank=1,
    )
    db.add(existing)
    db.commit()

    FakeRouter.extraction = OpportunityExtraction(opportunities=[candidate()])
    FakeRouter.fail = False
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)
    result = asyncio.run(
        opportunity_matching.generate_opportunities(db, second, force=True)
    )
    assert result["status"] == "needs_review"
    row = result["opportunities"][0]
    assert row.duplicate_warning
    assert row.status == "needs_review"
    assert row.is_primary is False


def test_provider_failure_is_persisted(db, monkeypatch):
    startup = make_startup(db, name="Provider Failure Co")
    make_research(db, startup)
    FakeRouter.fail = True
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)
    result = asyncio.run(
        opportunity_matching.generate_opportunities(db, startup, force=True)
    )
    assert result["status"] == "failed"
    assert "AI provider failed" in result["error"]
    assert startup.opportunity_status == "failed"


def test_opportunity_api_generate_edit_approve_reject(client, db, monkeypatch):
    campaign = client.post(
        "/api/founder-outreach/campaigns",
        json={"name": "API opportunities", "daily_limit": 1},
    ).json()
    startup = make_startup(db, name="API Opp Co", campaign=db.get(OutreachCampaign, campaign["id"]))
    make_research(db, startup)

    FakeRouter.extraction = OpportunityExtraction(
        opportunities=[
            candidate(),
            candidate(
                title="Customer support triage agent",
                evidence_ids=["E1"],
                context=(
                    "The site describes AI agents and automation for customer-facing teams."
                ),
                contribution=(
                    "Build a lightweight agent that classifies support requests, retrieves "
                    "relevant product context and drafts a grounded reply for human review."
                ),
                skill="LLM applications, RAG and workflow automation",
            ),
        ]
    )
    FakeRouter.fail = False
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)

    generated = client.post(
        f"/api/founder-outreach/startups/{startup.id}/opportunities?force=true"
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["status"] == "completed"
    assert len(body["opportunities"]) == 2
    primary = body["opportunities"][0]
    assert primary["is_primary"] is True
    assert primary["scores"]["overall"] >= 55
    opportunity_id = primary["id"]

    listed = client.get(
        f"/api/founder-outreach/opportunities?campaign_id={campaign['id']}"
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    evidence = client.get(
        f"/api/founder-outreach/opportunities/{opportunity_id}/evidence"
    )
    assert evidence.status_code == 200
    assert evidence.json()["evidence"][0]["url"] == "https://acme.example/"

    edited = client.patch(
        f"/api/founder-outreach/opportunities/{opportunity_id}",
        json={"expected_outcome": "A quantified pilot with the sales team."},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["expected_outcome"] == "A quantified pilot with the sales team."
    assert edited.json()["status"] == "draft"

    approved = client.post(
        f"/api/founder-outreach/opportunities/{opportunity_id}/approve",
        json={"notes": "Specific and evidence-backed."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["is_primary"] is True

    rejected = client.post(
        f"/api/founder-outreach/opportunities/{body['opportunities'][1]['id']}/reject",
        json={"reason": "Too close to the primary option."},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"


def test_opportunity_profile_is_editable(client):
    profile = client.get("/api/founder-outreach/settings/opportunity-profile")
    assert profile.status_code == 200
    assert "Python engineering and backend development" in profile.json()["capabilities"]

    updated = client.put(
        "/api/founder-outreach/settings/opportunity-profile",
        json={
            "headline": "Applied AI engineer",
            "capabilities": ["Python", "RAG", "AI evaluation"],
            "constraints": ["Only use verified profile facts."],
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["headline"] == "Applied AI engineer"
    assert body["capabilities"] == ["Python", "RAG", "AI evaluation"]
    assert body["constraints"] == ["Only use verified profile facts."]

@pytest.mark.parametrize(
    "name,area,title,skills,context,contribution",
    [
        (
            "Sales SaaS Co",
            "Sales and revenue enablement",
            "Lead enrichment and qualification service",
            "Python, RAG and workflow automation",
            "The site describes a B2B SaaS product for sales teams that qualify inbound leads.",
            "Build a Python enrichment service that scores and routes incoming leads.",
        ),
        (
            "Fintech Risk Co",
            "Data and analytics",
            "Fraud signal review and case summarisation",
            "Python, NLP and LLM applications",
            "The site describes claims review and anomaly detection workflows for financial teams.",
            "Build a grounded document review pipeline that extracts signals and drafts case summaries.",
        ),
        (
            "AI Platform Co",
            "AI governance and reliability",
            "Evaluation harness for production agents",
            "AI evaluation, monitoring and Python",
            "The site describes agent workflows and production AI deployments.",
            "Build an evaluation and regression harness for tool-using agents in Python.",
        ),
        (
            "Robotics Ops Co",
            "Infrastructure and scalability",
            "Fleet telemetry and reliability pipeline",
            "Python, data pipelines and production deployment",
            "The site describes robots deployed across customer facilities.",
            "Build a telemetry ingestion and failure-analysis pipeline for deployed robots.",
        ),
    ],
)
def test_matching_different_industries(db, monkeypatch, name, area, title, skills, context, contribution):
    startup = make_startup(db, name=name)
    make_research(db, startup)
    industry_candidate = candidate(
        title=title,
        context=context,
        contribution=contribution,
        skill=skills,
    )
    industry_candidate.business_area = area
    FakeRouter.extraction = OpportunityExtraction(opportunities=[industry_candidate])
    FakeRouter.fail = False
    monkeypatch.setattr(opportunity_matching, "AIRouter", FakeRouter)

    result = asyncio.run(
        opportunity_matching.generate_opportunities(db, startup, force=True)
    )
    assert result["status"] == "completed"
    row = result["opportunities"][0]
    assert row.business_area == area
    assert row.title == title
    assert row.overall_score >= 55
    assert row.evidence
    if "Sales" not in area:
        assert "sales" not in row.title.lower()
