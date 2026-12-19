from __future__ import annotations

import io
import json
from pathlib import Path

from openpyxl import Workbook
from sqlalchemy import select

from app.db.models import FounderContact, OutreachCampaign, OutreachImportBatch, Startup
from app.services.founder_outreach.imports import parse_funding_date

CSV_HEADER = (
    "Company,Website,Funding date,Contact / founders,Email,Amount reported,"
    "Funding round,Location,What they do,Stage,Email type,Email source,Source file\n"
)
CSV_BODY = (
    "Acme AI,https://acme.example,2026-07-07,\"Ada Founder, Bob Founder\","
    "founder@acme.example,$3M,Seed,United States,Workflow AI agents,Seed,Founder,"
    "https://news.example/acme,Founder emails\n"
    "Beta Labs,https://beta.example,2025 Spring batch,Cara Contact,"
    "hello@beta.example,Undisclosed,Pre-seed,Europe,AI research,Pre-seed,"
    "Company inbox,https://news.example/beta,Startup directory\n"
    "Gamma Tools,https://gamma.example,2026-08,,team@gamma.example,$1M,Seed,"
    "Canada,Developer tools,Seed,Team member,https://news.example/gamma,"
    "Startup directory\n"
    "Delta Data,https://delta.example,not a date,Dan Founder,not-an-email,"
    "$2M,Seed,India,Data pipelines,Seed,Founder,https://news.example/delta,"
    "Founder emails\n"
    "Missing Name,https://missing.example,2026-01-02,,founder@missing.example,"
    "$4M,Seed,UK,AI agents,Seed,Founder,https://news.example/missing,"
    "Founder emails\n"
    "Acme AI,https://acme.example,2026-07-07,\"Ada Founder, Bob Founder\","
    "founder@acme.example,$3M,Seed,United States,Workflow AI agents,Seed,Founder,"
    "https://news.example/acme,Founder emails\n"
)


def upload(
    client,
    *,
    filename: str,
    content: bytes,
    mapping: dict | None = None,
    campaign_id: int | None = None,
    campaign_name: str | None = None,
):
    data = {}
    if mapping is not None:
        data["mapping"] = json.dumps(mapping)
    if campaign_id is not None:
        data["campaign_id"] = str(campaign_id)
    if campaign_name is not None:
        data["campaign_name"] = campaign_name
    content_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if filename.endswith(".xlsx")
        else "text/csv"
    )
    return client.post(
        "/api/founder-outreach/imports",
        files={"file": (filename, content, content_type)},
        data=data,
    )


def test_auto_mapping_preview_and_contact_classification(client):
    content = (CSV_HEADER + CSV_BODY).encode("utf-8")
    response = client.post(
        "/api/founder-outreach/imports/preview",
        files={"file": ("startups.csv", content, "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["header_row_number"] == 1
    assert body["mapping"]["startup_name"] == "Company"
    assert body["mapping"]["website"] == "Website"
    assert body["mapping"]["funding_date"] == "Funding date"
    assert body["mapping"]["founder_name"] == "Contact / founders"
    assert body["mapping"]["founder_email"] == "Email"
    assert body["mapping"]["industry"] == "What they do"
    assert body["mapping"]["stage"] == "Stage"
    assert body["audit_headers"]["email_source"] == "Email source"
    assert body["audit_headers"]["source_file"] == "Source file"
    assert body["row_count"] == 6
    assert body["valid_rows"] == 6
    assert body["ambiguous_funding_dates"] >= 3

    first = body["rows"][0]
    assert first["website"] == "https://acme.example"
    assert first["normalized_domain"] == "acme.example"
    assert first["founder_names"] == ["Ada Founder", "Bob Founder"]
    assert first["emails"] == ["founder@acme.example"]
    assert first["contact_type"] == "founder"
    assert first["funding_date"] == "2026-07-07"
    assert first["funding_date_precision"] == "day"
    assert first["raw_row"]["Email source"] == "https://news.example/acme"

    beta = body["rows"][1]
    assert beta["contact_type"] == "company_inbox"
    assert beta["funding_date"] is None
    assert beta["funding_date_status"] == "batch_label"
    assert beta["funding_date_ambiguous"] is True

    gamma = body["rows"][2]
    assert gamma["contact_type"] == "team_member"
    assert gamma["funding_date_status"] == "partial"


def test_import_preserves_rows_and_deduplicates(client, db):
    content = (CSV_HEADER + CSV_BODY).encode("utf-8")
    response = upload(client, filename="startups.csv", content=content)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["imported_startups"] == 5
    assert body["imported_contacts"] == 4
    assert body["duplicate_startups"] == 1
    assert body["duplicate_contacts"] == 1
    assert body["campaign"]["auto_send"] is False
    assert body["campaign"]["daily_limit"] == 10
    assert body["campaign"]["min_interval_seconds"] == 180
    assert body["campaign"]["max_interval_seconds"] == 300

    campaign = db.scalar(select(OutreachCampaign))
    assert campaign is not None
    assert campaign.auto_send is False
    assert campaign.daily_limit == 10

    batch = db.get(OutreachImportBatch, body["batch"]["id"])
    assert batch is not None
    assert batch.report["raw_file_preserved"] is True
    stored = Path(batch.stored_path)
    assert stored.exists()
    assert stored.read_bytes() == content

    acme = db.scalar(select(Startup).where(Startup.name == "Acme AI"))
    assert acme is not None
    assert acme.website == "https://acme.example"
    assert acme.website != acme.raw_row["Email source"]
    assert acme.raw_row["Company"] == "Acme AI"
    assert acme.raw_row_number == 2
    assert acme.funding_date.isoformat() == "2026-07-07"
    assert acme.funding_date_precision == "day"

    acme_contact = db.scalar(
        select(FounderContact).where(FounderContact.email == "founder@acme.example")
    )
    assert acme_contact is not None
    assert acme_contact.contact_type == "founder"
    assert acme_contact.founder_names == ["Ada Founder", "Bob Founder"]
    assert acme_contact.auto_send_eligible is True
    assert acme_contact.review_required is False
    assert acme_contact.raw_row_number == 2

    beta_contact = db.scalar(
        select(FounderContact).where(FounderContact.email == "hello@beta.example")
    )
    assert beta_contact.contact_type == "company_inbox"
    assert beta_contact.auto_send_eligible is False
    assert beta_contact.review_required is True

    gamma_contact = db.scalar(
        select(FounderContact).where(FounderContact.email == "team@gamma.example")
    )
    assert gamma_contact.contact_type == "team_member"
    assert gamma_contact.auto_send_eligible is False

    missing = db.scalar(
        select(FounderContact).where(FounderContact.email == "founder@missing.example")
    )
    assert missing is not None
    assert missing.contact_type == "founder"
    assert missing.founder_names == []
    assert missing.review_required is True
    assert missing.auto_send_eligible is False

    delta = db.scalar(select(Startup).where(Startup.name == "Delta Data"))
    assert delta is not None
    delta_contacts = db.scalars(
        select(FounderContact).where(FounderContact.startup_id == delta.id)
    ).all()
    assert delta_contacts == []

    second = upload(client, filename="startups.csv", content=content)
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["imported_startups"] == 0
    assert second_body["imported_contacts"] == 0
    assert second_body["duplicate_startups"] == 6
    assert second_body["duplicate_contacts"] == 5


def test_manual_column_mapping(client, db):
    content = (
        "Org,Site,Date,People,Mail,Type,Notes\n"
        "Manual Co,manual.example,2026-02-03,Mia Founder,mia@manual.example,"
        "Founder,Imported manually\n"
    ).encode("utf-8")
    mapping = {
        "startup_name": "Org",
        "website": "Site",
        "funding_date": "Date",
        "founder_name": "People",
        "founder_email": "Mail",
        "contact_type": "Type",
        "notes": "Notes",
    }
    response = upload(
        client, filename="manual.csv", content=content, mapping=mapping
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["imported_startups"] == 1
    assert body["imported_contacts"] == 1
    startup = db.scalar(select(Startup).where(Startup.name == "Manual Co"))
    assert startup.website == "https://manual.example"
    assert startup.notes == "Imported manually"
    contact = db.scalar(
        select(FounderContact).where(FounderContact.email == "mia@manual.example")
    )
    assert contact.contact_type == "founder"
    assert contact.auto_send_eligible is True


def test_xlsx_import(client, db):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Funded startups"
    sheet.append(["Company", "Website", "Funding date", "Contact / founders", "Email", "Email type"])
    sheet.append(
        ["XLSX Co", "https://xlsx.example", "2026-03-04", "Xena Founder", "xena@xlsx.example", "Founder"]
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    response = upload(
        client,
        filename="startups.xlsx",
        content=buffer.getvalue(),
        campaign_name="XLSX campaign",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["batch"]["file_type"] == "xlsx"
    assert body["batch"]["report"]["sheet_name"] == "Funded startups"
    assert body["imported_startups"] == 1
    assert body["imported_contacts"] == 1
    startup = db.scalar(select(Startup).where(Startup.name == "XLSX Co"))
    assert startup is not None
    contact = db.scalar(
        select(FounderContact).where(FounderContact.email == "xena@xlsx.example")
    )
    assert contact.auto_send_eligible is True


def test_funding_date_parser_never_invents_dates():
    exact = parse_funding_date("2026-07-07")
    assert exact["funding_date"].isoformat() == "2026-07-07"
    assert exact["funding_date_precision"] == "day"
    assert exact["funding_date_ambiguous"] is False

    batch = parse_funding_date("2025 Spring batch")
    assert batch["funding_date"] is None
    assert batch["funding_date_status"] == "batch_label"
    assert batch["funding_batch_label"] == "2025 Spring batch"
    assert batch["funding_date_ambiguous"] is True

    month = parse_funding_date("2026-08")
    assert month["funding_date"] is None
    assert month["funding_date_precision"] == "month"
    assert month["funding_date_ambiguous"] is True

    year = parse_funding_date("2025")
    assert year["funding_date"] is None
    assert year["funding_date_precision"] == "year"
    assert year["funding_date_ambiguous"] is True

    bad = parse_funding_date("sometime last year")
    assert bad["funding_date"] is None
    assert bad["funding_date_status"] == "ambiguous"


def test_import_reports_missing_startup_name_and_bad_file(client, db):
    content = (
        CSV_HEADER
        + ",https://nameless.example,2026-01-01,Nameless,n@nameless.example,"
        "$1M,Seed,US,AI,Seed,Founder,https://news.example/x,Source\n"
    ).encode("utf-8")
    response = upload(client, filename="bad.csv", content=content)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["invalid_rows"] == 1
    assert body["imported_startups"] == 0
    assert db.scalar(select(Startup)) is None

    wrong = client.post(
        "/api/founder-outreach/imports/preview",
        files={"file": ("startups.xls", b"not-xlsx", "application/vnd.ms-excel")},
    )
    assert wrong.status_code == 422
    empty = client.post(
        "/api/founder-outreach/imports/preview",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert empty.status_code == 422


def test_campaign_and_contact_endpoints(client, db):
    created = client.post(
        "/api/founder-outreach/campaigns",
        json={"name": "Manual campaign", "daily_limit": 5},
    )
    assert created.status_code == 201, created.text
    campaign = created.json()
    assert campaign["auto_send"] is False
    assert campaign["daily_limit"] == 5

    content = (CSV_HEADER + CSV_BODY).encode("utf-8")
    upload(
        client,
        filename="startups.csv",
        content=content,
        campaign_id=campaign["id"],
        campaign_name="ignored",
    )
    overview = client.get(
        f"/api/founder-outreach/overview?campaign_id={campaign['id']}"
    )
    assert overview.status_code == 200
    assert overview.json()["startups_imported"] == 5
    assert overview.json()["company_inboxes"] == 1
    assert overview.json()["team_members"] == 1

    missing = db.scalar(
        select(FounderContact).where(FounderContact.email == "founder@missing.example")
    )
    updated = client.patch(
        f"/api/founder-outreach/contacts/{missing.id}",
        json={"name": "Morgan Founder"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["founder_names"] == ["Morgan Founder"]
    assert updated.json()["auto_send_eligible"] is True
    assert updated.json()["review_required"] is False
