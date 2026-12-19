from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dateutil import parser as date_parser
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, ValidationFailure
from app.core.security import sanitize_filename
from app.core.timeutils import iso
from app.db.models import (
    FounderContact,
    OutreachCampaign,
    OutreachImportBatch,
    Startup,
)
from app.services import textutils
from app.services.activity import log_activity

MAX_IMPORT_ROWS = 5000
MAX_HEADER_SCAN_ROWS = 12

FIELD_ALIASES: dict[str, list[str]] = {
    "startup_name": [
        "startup name",
        "company",
        "company name",
        "startup",
        "organisation",
        "organization",
        "name",
    ],
    "website": ["website", "company website", "site", "web", "url", "homepage"],
    "funding_date": [
        "funding date",
        "funded date",
        "date funded",
        "funding announced",
        "announced date",
        "funding_date",
        "date",
    ],
    "founder_name": [
        "contact founders",
        "contact founder",
        "contact",
        "founders",
        "founder",
        "founder name",
        "contact name",
        "contact person",
        "people",
    ],
    "founder_email": ["email", "e mail", "founder email", "contact email", "email address"],
    "funding_amount": ["amount reported", "amount", "funding amount", "raise", "raised"],
    "funding_round": ["funding round", "round", "funding stage"],
    "country": ["location", "country", "hq", "headquarters", "based in"],
    "industry": [
        "what they do",
        "what they do description",
        "industry",
        "sector",
        "description",
        "business",
    ],
    "stage": ["stage", "company stage"],
    "notes": ["notes", "note", "comments", "remarks"],
    "contact_type": [
        "email type",
        "contact type",
        "contact classification",
        "email classification",
    ],
    "founder_linkedin": ["founder linkedin", "linkedin", "contact linkedin"],
    "timezone": ["timezone", "time zone"],
}

AUDIT_ALIASES: dict[str, list[str]] = {
    "email_source": ["email source", "source", "email_source"],
    "source_file": ["source file", "source_file", "file", "source sheet"],
}

REQUIRED_FIELDS = ("startup_name", "website", "funding_date", "founder_name", "founder_email")
AUDIT_FIELDS = tuple(AUDIT_ALIASES)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _norm_header(value: object) -> str:
    text = str(value or "").strip().lower()
    text = text.replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def _unique_headers(values: list[object]) -> list[str]:
    headers: list[str] = []
    used: dict[str, int] = {}
    for index, value in enumerate(values, start=1):
        raw = str(value or "").strip()
        if not raw:
            raw = f"Column {index}"
        count = used.get(raw, 0) + 1
        used[raw] = count
        headers.append(raw if count == 1 else f"{raw} ({count})")
    return headers


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _find_header(headers: list[str], aliases: list[str]) -> str | None:
    normalized = {_norm_header(header): header for header in headers}
    for alias in aliases:
        hit = normalized.get(_norm_header(alias))
        if hit:
            return hit
    return None


def suggest_mapping(headers: list[str]) -> tuple[dict[str, str], list[str], dict[str, str]]:
    mapping: dict[str, str] = {}
    used: set[str] = set()
    normalized_aliases = {
        field: {_norm_header(alias) for alias in aliases}
        for field, aliases in FIELD_ALIASES.items()
    }
    for field, aliases in normalized_aliases.items():
        for header in headers:
            if header in used:
                continue
            if _norm_header(header) in aliases:
                mapping[field] = header
                used.add(header)
                break
    audit = {
        field: header
        for field, aliases in AUDIT_ALIASES.items()
        if (header := _find_header(headers, aliases)) is not None
    }
    unmatched = [
        header
        for header in headers
        if header not in used and header not in set(audit.values())
    ]
    return mapping, unmatched, audit


def resolve_mapping(
    headers: list[str], supplied: dict | None
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    if not supplied:
        return suggest_mapping(headers)
    mapping: dict[str, str] = {}
    normalized = {_norm_header(header): header for header in headers}
    for field, header_value in supplied.items():
        if field not in FIELD_ALIASES:
            raise ValidationFailure(f"Unknown import field '{field}'.")
        wanted = str(header_value or "").strip()
        if not wanted:
            continue
        actual = wanted if wanted in headers else normalized.get(_norm_header(wanted))
        if actual is None:
            raise ValidationFailure(f"Column '{wanted}' was not found in the spreadsheet.")
        mapping[field] = actual
    audit = {
        field: header
        for field, aliases in AUDIT_ALIASES.items()
        if (header := _find_header(headers, aliases)) is not None
    }
    used = set(mapping.values())
    unmatched = [
        header
        for header in headers
        if header not in used and header not in set(audit.values())
    ]
    return mapping, unmatched, audit


def _decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationFailure("CSV files must be UTF-8 or Windows-1252 encoded.")


def _read_csv(content: bytes) -> tuple[list[list[str]], str | None]:
    text = _decode_csv(content)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[_cell(value) for value in row] for row in csv.reader(io.StringIO(text), dialect)]
    return rows, None


def _read_xlsx(content: bytes) -> tuple[list[list[str]], str | None]:
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises several exception types
        raise ValidationFailure("The XLSX file could not be read.") from exc
    try:
        sheet = workbook.active
        rows = []
        for row in sheet.iter_rows(values_only=True):
            rows.append([_cell(value) for value in row])
            if len(rows) >= MAX_IMPORT_ROWS + MAX_HEADER_SCAN_ROWS:
                break
        return rows, sheet.title
    finally:
        workbook.close()


def _detect_header_row(rows: list[list[str]]) -> int:
    best_index = 0
    best_score = 0
    alias_headers = {
        _norm_header(alias)
        for aliases in FIELD_ALIASES.values()
        for alias in aliases
    }
    for index, row in enumerate(rows[:MAX_HEADER_SCAN_ROWS]):
        normalized = {_norm_header(value) for value in row if str(value).strip()}
        score = len(normalized & alias_headers)
        if score > best_score:
            best_index = index
            best_score = score
    if best_score >= 2:
        return best_index
    for index, row in enumerate(rows):
        if any(str(value).strip() for value in row):
            return index
    return 0


def parse_spreadsheet(filename: str, content: bytes) -> dict:
    suffix = Path(sanitize_filename(filename)).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise ValidationFailure("Upload a CSV or XLSX spreadsheet.")
    if not content:
        raise ValidationFailure("The uploaded spreadsheet is empty.")
    if len(content) > get_settings().max_upload_mb * 1024 * 1024:
        raise ValidationFailure("The spreadsheet exceeds the upload size limit.")
    if suffix == ".xlsx" and not content.startswith(b"PK"):
        raise ValidationFailure("The file does not look like a valid XLSX workbook.")
    rows, sheet_name = _read_xlsx(content) if suffix == ".xlsx" else _read_csv(content)
    if not rows:
        raise ValidationFailure("The spreadsheet has no rows.")
    header_index = _detect_header_row(rows)
    headers = _unique_headers(rows[header_index])
    data_rows = [
        {"row_number": index + 1, "values": values}
        for index, values in enumerate(rows)
        if index > header_index and any(str(value).strip() for value in values)
    ]
    if len(data_rows) > MAX_IMPORT_ROWS:
        raise ValidationFailure(f"Import at most {MAX_IMPORT_ROWS} rows at a time.")
    return {
        "file_type": suffix.lstrip("."),
        "sheet_name": sheet_name,
        "headers": headers,
        "header_row_number": header_index + 1,
        "preamble": rows[:header_index],
        "rows": data_rows,
    }


def split_founder_names(value: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\band\b|\+|/)\s*", value or "", flags=re.I)
    result = []
    seen = set()
    for part in parts:
        name = textutils.normalize_ws(part)
        key = name.lower()
        if name and key not in seen:
            seen.add(key)
            result.append(name)
    return result


def _parse_website(value: str) -> dict:
    raw = textutils.normalize_ws(value)
    if not raw:
        return {"website": "", "domain": "", "valid": False, "issue": "Website is missing."}
    candidate = raw if re.match(r"^https?://", raw, re.I) else f"https://{raw}"
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower()
        if parts.scheme.lower() not in {"http", "https"} or not host:
            raise ValueError("invalid host")
        if parts.username or parts.password:
            raise ValueError("credentials are not allowed")
        if "." not in host and host != "localhost":
            raise ValueError("host is not a public domain")
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_reserved or ip.is_link_local:
                raise ValueError("private address")
        except ValueError as exc:
            if "private address" in str(exc):
                raise
        port = f":{parts.port}" if parts.port else ""
        netloc = f"{host}{port}"
        path = parts.path.rstrip("/") or ""
        website = urlunsplit((parts.scheme.lower(), netloc, path, "", ""))
        return {
            "website": website,
            "domain": host.removeprefix("www."),
            "valid": True,
            "issue": "",
        }
    except (ValueError, AttributeError):
        return {
            "website": raw,
            "domain": "",
            "valid": False,
            "issue": f"Website is not a valid public HTTP(S) URL: {raw[:160]}",
        }


def _normalize_email(value: str) -> str:
    return value.strip().strip("<>").lower()


def _emails(value: str) -> tuple[list[str], list[str]]:
    found = []
    seen = set()
    for match in EMAIL_RE.findall(value or ""):
        email = _normalize_email(match)
        if email not in seen:
            seen.add(email)
            found.append(email)
    issues = []
    if str(value or "").strip() and not found:
        issues.append(f"Email is invalid: {str(value).strip()[:160]}")
    return found, issues


def _full_date_regex() -> re.Pattern[str]:
    month = (
        r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|"
        r"nov(?:ember)?|dec(?:ember)?"
    )
    return re.compile(
        rf"(?:\b\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}\b"
        rf"|\b\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}\b"
        rf"|\b(?:{month})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,)?\s+\d{{4}}\b"
        rf"|\b\d{{1,2}}\s+(?:{month})(?:,)?\s+\d{{4}}\b)",
        re.I,
    )


def parse_funding_date(value: str) -> dict:
    text = textutils.normalize_ws(value)
    result = {
        "funding_date": None,
        "funding_date_text": text[:120],
        "funding_date_precision": "unknown",
        "funding_date_status": "missing" if not text else "ambiguous",
        "funding_date_ambiguous": bool(text),
        "funding_batch_label": "",
        "issues": [],
    }
    if not text:
        result["funding_date_ambiguous"] = False
        return result
    lowered = text.lower()
    if "batch" in lowered and re.search(r"\b(?:19|20)\d{2}\b", lowered) and re.search(
        r"spring|summer|fall|autumn|winter", lowered
    ):
        result.update(
            funding_date_precision="batch",
            funding_date_status="batch_label",
            funding_batch_label=text[:120],
        )
        result["issues"].append(
            "Funding date is a batch label; no exact funding date was inferred."
        )
        return result
    full = _full_date_regex().search(text)
    if full:
        try:
            parsed = date_parser.parse(full.group(0), fuzzy=False).date()
        except (ValueError, OverflowError):
            result["issues"].append("Funding date could not be parsed.")
            return result
        result.update(
            funding_date=parsed,
            funding_date_precision="day",
            funding_date_status="parsed",
            funding_date_ambiguous=False,
        )
        return result
    if re.fullmatch(r"(?:19|20)\d{2}", text):
        result.update(funding_date_precision="year", funding_date_status="partial")
        result["issues"].append("Funding date has only a year; review before prioritizing.")
        return result
    if (
        re.fullmatch(r"(?:19|20)\d{2}[-/.]\d{1,2}", text)
        or re.search(
            r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
            r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
            r"dec(?:ember)?)\s+(?:19|20)\d{2}\b",
            text,
            re.I,
        )
    ):
        result.update(funding_date_precision="month", funding_date_status="partial")
        result["issues"].append(
            "Funding date has only a month/year; review before prioritizing."
        )
        return result
    result["issues"].append("Funding date is ambiguous; review before prioritizing.")
    return result


def classify_contact(raw_type: str, email: str, founder_names: list[str]) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", (raw_type or "").lower()).strip()
    if normalized:
        if "team" in normalized:
            return "team_member"
        if any(term in normalized for term in ("company", "inbox", "general", "support")):
            return "company_inbox"
        if any(
            term in normalized
            for term in ("founder", "cofounder", "co founder", "ceo")
        ):
            return "founder"
        return "unknown"
    local = email.split("@", 1)[0].lower() if "@" in email else ""
    if local in {"team", "team member"}:
        return "team_member"
    if local in {"info", "hello", "contact", "support", "sales", "admin", "hi"}:
        return "company_inbox"
    if founder_names:
        return "founder"
    return "unknown"


def _row_value(values: list[str], headers: list[str], header: str | None) -> str:
    if not header:
        return ""
    try:
        return values[headers.index(header)]
    except (ValueError, IndexError):
        return ""


def normalize_row(
    *,
    values: list[str],
    headers: list[str],
    mapping: dict[str, str],
    audit: dict[str, str],
    row_number: int,
    source_file: str,
) -> dict:
    def value(field: str) -> str:
        return _row_value(values, headers, mapping.get(field))

    startup_name = textutils.normalize_ws(value("startup_name"))
    website_info = _parse_website(value("website"))
    funding = parse_funding_date(value("funding_date"))
    founder_names = split_founder_names(value("founder_name"))
    emails, email_issues = _emails(value("founder_email"))
    raw_type = textutils.normalize_ws(value("contact_type"))
    contact_type = classify_contact(
        raw_type, emails[0] if emails else "", founder_names
    )
    stage = textutils.normalize_ws(value("stage"))
    notes = [textutils.normalize_ws(value("notes")), stage]
    issues = list(funding["issues"]) + email_issues
    invalid = False
    if not startup_name:
        issues.append("Startup name is missing; row cannot be imported.")
        invalid = True
    if not website_info["valid"]:
        issues.append(website_info["issue"])
    if not emails:
        issues.append("No valid contact email was provided.")
    if not founder_names and contact_type == "founder":
        issues.append("Founder name is missing; this contact needs review.")
    email_source = _row_value(values, headers, audit.get("email_source"))
    audit_source_file = _row_value(values, headers, audit.get("source_file")) or source_file
    dedupe_key = (
        f"domain:{website_info['domain']}"
        if website_info["domain"]
        else f"name:{textutils.compact_key(startup_name)}"
    )
    if not website_info["domain"] and startup_name:
        issues.append("Startup has no valid domain; duplicate detection uses its name.")
    return {
        "row_number": row_number,
        "startup_name": startup_name,
        "normalized_name": textutils.compact_key(startup_name)[:300],
        "website": website_info["website"],
        "normalized_domain": website_info["domain"],
        "website_valid": website_info["valid"],
        "dedupe_key": dedupe_key,
        "funding_date": funding["funding_date"],
        "funding_date_text": funding["funding_date_text"],
        "funding_date_precision": funding["funding_date_precision"],
        "funding_date_status": funding["funding_date_status"],
        "funding_date_ambiguous": funding["funding_date_ambiguous"],
        "funding_batch_label": funding["funding_batch_label"],
        "funding_amount": textutils.normalize_ws(value("funding_amount"))[:120],
        "funding_round": textutils.normalize_ws(value("funding_round"))[:120],
        "country": textutils.normalize_ws(value("country"))[:120],
        "industry": textutils.normalize_ws(value("industry")),
        "notes": "; ".join(item for item in notes if item),
        "founder_names": founder_names,
        "emails": emails,
        "contact_type": contact_type,
        "email_type_raw": raw_type,
        "email_source": email_source[:2000],
        "founder_linkedin": textutils.normalize_ws(value("founder_linkedin"))[:1000],
        "timezone": textutils.normalize_ws(value("timezone"))[:80],
        "source_file": audit_source_file[:255],
        "raw_row": dict(zip(headers, values)),
        "issues": issues,
        "invalid": invalid,
    }


def _normalize_rows(
    parsed: dict, mapping: dict[str, str], audit: dict[str, str], filename: str
) -> list[dict]:
    return [
        normalize_row(
            values=row["values"],
            headers=parsed["headers"],
            mapping=mapping,
            audit=audit,
            row_number=row["row_number"],
            source_file=filename,
        )
        for row in parsed["rows"]
    ]


def preview_spreadsheet(filename: str, content: bytes, mapping: dict | None = None) -> dict:
    parsed = parse_spreadsheet(filename, content)
    resolved, unmatched, audit = resolve_mapping(parsed["headers"], mapping)
    rows = _normalize_rows(parsed, resolved, audit, Path(filename).name)
    missing = [field for field in REQUIRED_FIELDS if field not in resolved]
    return {
        "filename": Path(filename).name,
        "file_type": parsed["file_type"],
        "sheet_name": parsed["sheet_name"],
        "header_row_number": parsed["header_row_number"],
        "headers": parsed["headers"],
        "mapping": resolved,
        "suggested_mapping": suggest_mapping(parsed["headers"])[0]
        if mapping is None
        else resolved,
        "unmatched_headers": unmatched,
        "audit_headers": audit,
        "missing_required_columns": missing,
        "row_count": len(rows),
        "valid_rows": sum(1 for row in rows if not row["invalid"]),
        "invalid_rows": sum(1 for row in rows if row["invalid"]),
        "ambiguous_funding_dates": sum(
            1 for row in rows if row["funding_date_ambiguous"]
        ),
        "rows": rows[:10],
    }


def _store_upload(filename: str, content: bytes) -> tuple[Path, str]:
    digest = hashlib.sha256(content).hexdigest()
    suffix = Path(sanitize_filename(filename)).suffix.lower()
    directory = get_settings().uploads_dir / "founder_outreach"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}{suffix}"
    if not path.exists():
        path.write_bytes(content)
    return path, digest


def get_campaign(
    db: Session, campaign_id: int | None = None, campaign_name: str | None = None
) -> OutreachCampaign:
    if campaign_id is not None:
        campaign = db.get(OutreachCampaign, campaign_id)
        if campaign is None:
            raise NotFoundError("Outreach campaign not found.")
        return campaign
    name = textutils.normalize_ws(campaign_name or "Imported founder outreach")[:200]
    campaign = db.scalar(select(OutreachCampaign).where(OutreachCampaign.name == name))
    if campaign is None:
        campaign = OutreachCampaign(name=name)
        db.add(campaign)
        db.flush()
    return campaign


def import_spreadsheet(
    db: Session,
    *,
    filename: str,
    content: bytes,
    mapping: dict | None = None,
    campaign_id: int | None = None,
    campaign_name: str | None = None,
) -> dict:
    parsed = parse_spreadsheet(filename, content)
    resolved, unmatched, audit = resolve_mapping(parsed["headers"], mapping)
    missing = [field for field in REQUIRED_FIELDS if field not in resolved]
    if "startup_name" not in resolved:
        raise ValidationFailure("Map a startup name column before importing.")
    campaign = get_campaign(db, campaign_id, campaign_name)
    stored_path, digest = _store_upload(filename, content)
    normalized_file = Path(sanitize_filename(filename)).name
    rows = _normalize_rows(parsed, resolved, audit, normalized_file)
    batch = OutreachImportBatch(
        campaign_id=campaign.id,
        filename=normalized_file,
        stored_path=str(stored_path),
        sha256=digest,
        file_type=parsed["file_type"],
        mapping=resolved,
        headers=parsed["headers"],
        row_count=len(rows),
        status="running",
    )
    db.add(batch)
    db.flush()

    campaign_startups = db.scalars(
        select(Startup).where(Startup.campaign_id == campaign.id)
    ).all()
    existing_startups = {row.dedupe_key: row for row in campaign_startups}
    existing_startup_names = {
        row.normalized_name: row for row in campaign_startups if row.normalized_name
    }
    existing_contacts = {
        (row.startup_id, row.email)
        for row in db.scalars(
            select(FounderContact).where(FounderContact.campaign_id == campaign.id)
        ).all()
    }
    imported_startups = 0
    imported_contacts = 0
    duplicate_rows = 0
    invalid_rows = 0
    duplicate_startups = 0
    duplicate_contacts = 0
    row_results: list[dict] = []

    try:
        for row in rows:
            result = {
                "row_number": row["row_number"],
                "startup_name": row["startup_name"],
                "status": "imported",
                "issues": list(row["issues"]),
                "startup_id": None,
                "contact_ids": [],
            }
            if row["invalid"]:
                invalid_rows += 1
                result.update(status="invalid", raw_row=row["raw_row"])
                row_results.append(result)
                continue
            startup = existing_startups.get(row["dedupe_key"]) or existing_startup_names.get(
                row["normalized_name"]
            )
            is_duplicate_startup = startup is not None
            if startup is None:
                startup = Startup(
                    campaign_id=campaign.id,
                    import_batch_id=batch.id,
                    name=row["startup_name"][:300],
                    normalized_name=row["normalized_name"],
                    website=row["website"][:2000],
                    normalized_domain=row["normalized_domain"][:255],
                    dedupe_key=row["dedupe_key"][:500],
                    funding_date=row["funding_date"],
                    funding_date_text=row["funding_date_text"][:120],
                    funding_date_precision=row["funding_date_precision"],
                    funding_date_status=row["funding_date_status"],
                    funding_date_ambiguous=row["funding_date_ambiguous"],
                    funding_batch_label=row["funding_batch_label"][:120],
                    funding_amount=row["funding_amount"],
                    funding_round=row["funding_round"],
                    country=row["country"],
                    industry=row["industry"],
                    notes=row["notes"],
                    raw_row=row["raw_row"],
                    raw_row_number=row["row_number"],
                    source_file=row["source_file"],
                )
                db.add(startup)
                db.flush()
                existing_startups[row["dedupe_key"]] = startup
                existing_startup_names[row["normalized_name"]] = startup
                imported_startups += 1
            else:
                duplicate_startups += 1
                duplicate_rows += 1
                result["status"] = "duplicate"
                result["issues"].append(
                    "Startup already exists in this campaign; its existing record was reused."
                )
            result["startup_id"] = startup.id

            created_contacts = 0
            for email in row["emails"]:
                pair = (startup.id, email)
                if pair in existing_contacts:
                    duplicate_contacts += 1
                    duplicate_rows += 1
                    result["issues"].append(
                        f"Contact already exists for this startup: {email}"
                    )
                    continue
                contact_type = row["contact_type"]
                review_required = (
                    contact_type != "founder" or not row["founder_names"]
                )
                auto_send_eligible = (
                    contact_type == "founder" and bool(row["founder_names"])
                )
                status = "needs_review" if review_required else "eligible"
                contact = FounderContact(
                    campaign_id=campaign.id,
                    startup_id=startup.id,
                    import_batch_id=batch.id,
                    name=(
                        row["founder_names"][0] if row["founder_names"] else ""
                    )[:300],
                    founder_names=row["founder_names"],
                    email=email,
                    role=contact_type,
                    contact_type=contact_type,
                    email_type_raw=row["email_type_raw"],
                    email_source=row["email_source"],
                    linkedin=row["founder_linkedin"],
                    country=row["country"],
                    timezone=row["timezone"],
                    source="spreadsheet",
                    status=status,
                    review_required=review_required,
                    auto_send_eligible=auto_send_eligible,
                    raw_row=row["raw_row"],
                    raw_row_number=row["row_number"],
                    source_file=row["source_file"],
                )
                db.add(contact)
                db.flush()
                existing_contacts.add(pair)
                imported_contacts += 1
                created_contacts += 1
                result["contact_ids"].append(contact.id)
            if is_duplicate_startup and not created_contacts:
                result["status"] = "duplicate"
                result["raw_row"] = row["raw_row"]
            row_results.append(result)

        if invalid_rows or duplicate_rows:
            batch.status = "completed_with_warnings"
        else:
            batch.status = "completed"
        batch.imported_startups = imported_startups
        batch.imported_contacts = imported_contacts
        batch.duplicate_rows = duplicate_rows
        batch.invalid_rows = invalid_rows
        batch.report = {
            "missing_required_columns": missing,
            "unmatched_headers": unmatched,
            "audit_headers": audit,
            "header_row_number": parsed["header_row_number"],
            "sheet_name": parsed["sheet_name"],
            "duplicate_startups": duplicate_startups,
            "duplicate_contacts": duplicate_contacts,
            "raw_file_preserved": True,
            "row_results": row_results,
        }
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ValidationFailure(
            "The import conflicted with an existing record."
        ) from exc
    except Exception:
        db.rollback()
        raise

    db.refresh(batch)
    db.refresh(campaign)
    log_activity(
        db,
        "founder_outreach_import",
        f"Imported founder outreach spreadsheet '{normalized_file}': "
        f"{imported_startups} startup(s), {imported_contacts} contact(s).",
        meta={
            "campaign_id": campaign.id,
            "batch_id": batch.id,
            "invalid_rows": invalid_rows,
            "duplicate_rows": duplicate_rows,
        },
    )
    return {
        "campaign": serialize_campaign(campaign),
        "batch": serialize_batch(batch),
        "imported_startups": imported_startups,
        "imported_contacts": imported_contacts,
        "duplicate_startups": duplicate_startups,
        "duplicate_contacts": duplicate_contacts,
        "duplicate_rows": duplicate_rows,
        "invalid_rows": invalid_rows,
        "missing_required_columns": missing,
        "unmatched_headers": unmatched,
        "audit_headers": audit,
        "row_results": row_results,
    }


def serialize_campaign(campaign: OutreachCampaign) -> dict:
    return {
        "id": campaign.id,
        "name": campaign.name,
        "status": campaign.status,
        "auto_send": campaign.auto_send,
        "campaign_approved_at": iso(campaign.campaign_approved_at),
        "daily_limit": campaign.daily_limit,
        "min_interval_seconds": campaign.min_interval_seconds,
        "max_interval_seconds": campaign.max_interval_seconds,
        "send_window_start": campaign.send_window_start,
        "send_window_end": campaign.send_window_end,
        "timezone": campaign.timezone,
        "weekdays_only": campaign.weekdays_only,
        "include_company_inboxes": campaign.include_company_inboxes,
        "include_team_members": campaign.include_team_members,
        "min_personalization_score": campaign.min_personalization_score,
        "rules": campaign.rules or {},
        "created_at": iso(campaign.created_at),
        "updated_at": iso(campaign.updated_at),
    }


def serialize_batch(batch: OutreachImportBatch) -> dict:
    return {
        "id": batch.id,
        "campaign_id": batch.campaign_id,
        "filename": batch.filename,
        "stored_path": batch.stored_path,
        "sha256": batch.sha256,
        "file_type": batch.file_type,
        "mapping": batch.mapping or {},
        "headers": batch.headers or [],
        "report": batch.report or {},
        "row_count": batch.row_count,
        "imported_startups": batch.imported_startups,
        "imported_contacts": batch.imported_contacts,
        "duplicate_rows": batch.duplicate_rows,
        "invalid_rows": batch.invalid_rows,
        "status": batch.status,
        "created_at": iso(batch.created_at),
    }


def serialize_startup(startup: Startup) -> dict:
    return {
        "id": startup.id,
        "campaign_id": startup.campaign_id,
        "name": startup.name,
        "website": startup.website,
        "normalized_domain": startup.normalized_domain,
        "funding_date": startup.funding_date.isoformat()
        if startup.funding_date
        else None,
        "funding_date_text": startup.funding_date_text,
        "funding_date_precision": startup.funding_date_precision,
        "funding_date_status": startup.funding_date_status,
        "funding_date_ambiguous": startup.funding_date_ambiguous,
        "funding_batch_label": startup.funding_batch_label,
        "funding_amount": startup.funding_amount,
        "funding_round": startup.funding_round,
        "country": startup.country,
        "industry": startup.industry,
        "notes": startup.notes,
        "research_status": startup.research_status,
        "opportunity_status": startup.opportunity_status,
        "opportunity_error": startup.opportunity_error,
        "opportunities_generated_at": iso(startup.opportunities_generated_at),
        "raw_row_number": startup.raw_row_number,
        "source_file": startup.source_file,
        "created_at": iso(startup.created_at),
    }


def serialize_contact(contact: FounderContact) -> dict:
    return {
        "id": contact.id,
        "campaign_id": contact.campaign_id,
        "startup_id": contact.startup_id,
        "name": contact.name,
        "founder_names": contact.founder_names or [],
        "email": contact.email,
        "role": contact.role,
        "contact_type": contact.contact_type,
        "email_type_raw": contact.email_type_raw,
        "email_source": contact.email_source,
        "linkedin": contact.linkedin,
        "country": contact.country,
        "timezone": contact.timezone,
        "status": contact.status,
        "review_required": contact.review_required,
        "auto_send_eligible": contact.auto_send_eligible,
        "raw_row_number": contact.raw_row_number,
        "source_file": contact.source_file,
        "created_at": iso(contact.created_at),
    }
