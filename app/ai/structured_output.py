from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.core.errors import InvalidStructuredOutput

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> Any:
    """Parse JSON from a model response, tolerating code fences and prose."""
    raw = (text or "").strip()
    if not raw:
        raise InvalidStructuredOutput("The model returned an empty response.")
    candidates: list[str] = [raw]
    fence = _FENCE_RE.search(raw)
    if fence:
        candidates.insert(0, fence.group(1).strip())
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start : end + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise InvalidStructuredOutput("The model response did not contain valid JSON.")


def validate_payload(schema: type[T], payload: Any) -> T:
    try:
        if isinstance(payload, schema):
            return payload
        return schema.model_validate(payload)
    except ValidationError as exc:
        raise InvalidStructuredOutput(
            f"Structured output failed validation ({exc.error_count()} issue(s))."
        ) from exc


def parse_structured(schema: type[T], text: str) -> T:
    return validate_payload(schema, extract_json(text))


def json_schema_prompt(schema: type[BaseModel]) -> str:
    return json.dumps(schema.model_json_schema(), ensure_ascii=False)


def repair_messages(messages: list[dict], bad_output: str, error: str) -> list[dict]:
    """One bounded repair attempt. The model is told exactly what was wrong."""
    trimmed = (bad_output or "")[:4000]
    return [
        *messages,
        {"role": "assistant", "content": trimmed},
        {
            "role": "user",
            "content": (
                "Your previous answer could not be used: "
                f"{error}. Return ONLY valid JSON matching the required schema. "
                "Do not add commentary."
            ),
        },
    ]
