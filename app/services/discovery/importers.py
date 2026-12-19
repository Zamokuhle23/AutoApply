from __future__ import annotations

import csv
import io
import json

from app.core.errors import ValidationFailure
from app.services.discovery.sources import canonicalize_url


def parse_import_file(filename: str, content: bytes) -> list[dict]:
    suffix = (filename or "").lower().rsplit(".", 1)[-1]
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationFailure("The import file must be UTF-8 encoded.") from exc
    if suffix == "json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationFailure(f"Invalid JSON: {exc.msg}") from exc
        items = payload.get("jobs") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ValidationFailure("JSON must contain an array of jobs or {\"jobs\": [...]}.")
        rows = [item for item in items if isinstance(item, dict)]
    else:
        reader = csv.DictReader(io.StringIO(text))
        rows = [dict(row) for row in reader]
    if not rows:
        raise ValidationFailure("No job rows were found in the file.")
    allowed = {
        "title", "company", "location", "work_mode", "employment_type", "salary_min",
        "salary_max", "currency", "description", "application_url", "source",
        "source_job_id", "posted_date", "closing_date", "url",
    }
    cleaned: list[dict] = []
    for row in rows:
        item = {key: value for key, value in row.items() if key in allowed and value not in (None, "")}
        if not item.get("application_url") and item.get("url"):
            item["application_url"] = item["url"]
        if not item.get("title") and not item.get("company"):
            continue
        for numeric in ("salary_min", "salary_max"):
            if numeric in item:
                try:
                    item[numeric] = float(item[numeric])
                except (TypeError, ValueError):
                    item.pop(numeric, None)
        if item.get("application_url"):
            item["canonical_url"] = canonicalize_url(str(item["application_url"]))
        item.setdefault("source", "import")
        cleaned.append(item)
    if not cleaned:
        raise ValidationFailure("No usable job rows were found.")
    return cleaned
