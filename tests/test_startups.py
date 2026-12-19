from __future__ import annotations

import asyncio

import httpx

from app.db.models import FundingSignal
from app.services.discovery.funding import parse_funding_title, refresh_funding


def test_funding_title_parsing():
    seed = parse_funding_title("Acme Robotics raises $8M seed to scale warehouse automation")
    assert seed["company"] == "Acme Robotics"
    assert seed["amount"] == "$8M"
    assert seed["round"] == "seed"

    series = parse_funding_title("Beta AI secures €12.5M Series A led by Example Ventures")
    assert "Beta AI" in series["company"]
    assert series["amount"].startswith("€")
    assert series["round"] == "series a"

    prefixed = parse_funding_title("Exclusive: Gamma Labs lands $3 million pre-seed")
    assert prefixed["company"] == "Gamma Labs"
    assert prefixed["round"] == "pre-seed"

    assert parse_funding_title("How to hire your first engineer") is None
    assert parse_funding_title("Company raises an undisclosed round") is None


def _rss(title: str, link: str, date: str = "Wed, 15 Jan 2026 12:00:00 GMT") -> str:
    return f"""<?xml version="1.0"?><rss><channel>
      <item>
        <title>{title}</title>
        <link>{link}</link>
        <description>Funding announcement</description>
        <pubDate>{date}</pubDate>
      </item>
    </channel></rss>"""


def test_refresh_funding_with_mocked_sources(db):
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "techcrunch.com" in host:
            return httpx.Response(
                200,
                text=_rss(
                    "Acme Robotics raises $8M seed to scale warehouse automation",
                    "https://techcrunch.com/acme-seed",
                ),
            )
        if "hn.algolia.com" in host:
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "title": "Beta AI raises €12M Series A",
                            "url": "https://news.example.com/beta-series-a",
                            "created_at": "2026-01-10T10:00:00Z",
                            "objectID": "1",
                        },
                        {
                            "title": "Ask HN: Who is hiring?",
                            "url": "https://news.ycombinator.com/item?id=2",
                            "created_at": "2026-01-10T10:00:00Z",
                            "objectID": "2",
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock:
            return await refresh_funding(db, days=90, client=mock)

    result = asyncio.run(run())
    assert result["new"] >= 2
    signals = db.query(FundingSignal).all()
    companies = {signal.company for signal in signals}
    assert "Acme Robotics" in companies
    assert any("Beta AI" in company for company in companies)
    sources = {signal.source for signal in signals}
    assert "techcrunch" in sources
    assert "hackernews" in sources

    async def run_again():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock:
            return await refresh_funding(db, days=90, client=mock)

    second = asyncio.run(run_again())
    assert second["new"] == 0


def test_startup_listing_and_round_filter(client, db):
    db.add_all(
        [
            FundingSignal(
                company="Seed Co", round="seed", amount="$2M", announced_date="2026-01-01",
                source="techcrunch", url="https://news.example.com/seed", summary="Seed Co raises $2M seed",
            ),
            FundingSignal(
                company="Series Co", round="series a", amount="$20M", announced_date="2026-01-02",
                source="techcrunch", url="https://news.example.com/series",
                summary="Series Co raises $20M Series A",
            ),
        ]
    )
    db.commit()
    listing = client.get("/api/startups?days=365").json()
    assert len(listing) == 2
    filtered = client.get("/api/startups?days=365&round=seed").json()
    assert [signal["company"] for signal in filtered] == ["Seed Co"]


def test_startup_import_creates_watchlist_and_jobs(client, db, monkeypatch):
    signal = FundingSignal(
        company="Acme Robotics",
        round="seed",
        amount="$8M",
        announced_date="2026-01-15",
        source="techcrunch",
        url="https://news.example.com/acme",
        summary="Acme Robotics raises $8M seed",
    )
    db.add(signal)
    db.commit()
    db.refresh(signal)

    async def fake_resolve(client_, company):
        return ("greenhouse", "acme")

    async def fake_fetch(client_, company, slug):
        assert slug == "acme"
        return [
            {
                "title": "Backend Engineer",
                "company": "Acme Robotics",
                "location": "Remote - EMEA",
                "work_mode": "remote",
                "employment_type": "Full-time",
                "description": "Python FastAPI PostgreSQL remote role",
                "application_url": "https://boards.greenhouse.io/acme/jobs/1",
                "source": "greenhouse:acme",
                "source_job_id": "1",
                "posted_date": None,
                "salary_min": None,
                "salary_max": None,
                "currency": "",
                "raw": {},
            }
        ]

    monkeypatch.setattr("app.services.discovery.funding.resolve_ats", fake_resolve)
    monkeypatch.setitem(
        __import__("app.services.discovery.funding", fromlist=["ATS_FETCHERS"]).ATS_FETCHERS,
        "greenhouse",
        fake_fetch,
    )

    response = client.post(f"/api/startups/{signal.id}/import")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1
    assert body["ats_type"] == "greenhouse"
    assert body["ats_slug"] == "acme"

    jobs = client.get("/api/jobs?startup=true").json()
    assert jobs["total"] == 1
    job = jobs["items"][0]
    assert job["startup"] is True
    assert job["funding_round"] == "seed"

    watchlist = client.get("/api/startups/watchlist").json()
    assert watchlist[0]["company"] == "Acme Robotics"
    assert watchlist[0]["ats_type"] == "greenhouse"


def test_startup_import_without_ats_is_reported(client, db, monkeypatch):
    signal = FundingSignal(
        company="Mystery Startup",
        round="seed",
        amount="$1M",
        announced_date="2026-01-15",
        source="hackernews",
        url="https://news.example.com/mystery",
        summary="Mystery Startup raises $1M seed",
    )
    db.add(signal)
    db.commit()
    db.refresh(signal)

    async def no_ats(client_, company):
        return None

    monkeypatch.setattr("app.services.discovery.funding.resolve_ats", no_ats)
    response = client.post(f"/api/startups/{signal.id}/import")
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 0
    assert "No public" in body["error"]
    assert client.get("/api/startups/watchlist").json()[0]["ats_type"] is None


def test_watchlist_crud(client):
    created = client.post(
        "/api/startups/watchlist",
        json={"company": "Manual Co", "ats_type": "lever", "ats_slug": "manual"},
    )
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["ats_type"] == "lever"
    assert client.delete(f"/api/startups/watchlist/{row['id']}").status_code == 200
    assert client.get("/api/startups/watchlist").json() == []

    invalid = client.post(
        "/api/startups/watchlist", json={"company": "Bad", "ats_type": "workday", "ats_slug": "x"}
    )
    assert invalid.status_code == 422
