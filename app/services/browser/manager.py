from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError, UnsafeOperation
from app.core.logging import get_logger
from app.core.security import safe_join
from app.core.timeutils import utcnow
from app.db.models import Document, Job
from app.schemas.document import DocumentContent
from app.schemas.profile import ProfileData
from app.services import textutils
from app.services.activity import log_activity
from app.services.applications.service import ensure_application

log = get_logger(__name__)

CAPTCHA_MARKERS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "i'm not a robot",
    "i am not a robot",
    "verify you are human",
    "two-factor",
    "2fa",
    "verification code",
    "one-time password",
    "mfa",
)
LOGIN_MARKERS = (
    "sign in to continue",
    "log in to continue",
    "you must be signed in",
    "create an account to apply",
)
CAPTCHA_SELECTORS = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    ".g-recaptcha",
    ".h-captcha",
    ".cf-turnstile",
    "[data-sitekey]",
)
LEGAL_MARKERS = (
    "consent",
    "privacy policy",
    "terms and conditions",
    "background check",
    "certify",
    "acknowledge",
    "declaration",
)
SUCCESS_MARKERS = (
    "thank you for applying",
    "application submitted",
    "application received",
    "we have received your application",
    "your application has been submitted",
    "successfully submitted",
)
LEGAL_BLOCK_MARKERS = (
    "i certify",
    "authorize a background check",
    "background check",
    "i agree to the terms",
    "legal declaration",
    "privacy consent",
)

FIELD_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim().slice(0, 300);
  const generic = ['select...', 'select', 'choose...', 'choose', '-- select --'];
  const labelFor = (el) => {
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    if (el.id) {
      const explicit = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (explicit) return explicit.innerText;
    }
    const wrapping = el.closest('label');
    if (wrapping) return wrapping.innerText;
    const described = el.getAttribute('aria-labelledby');
    if (described) {
      const target = document.getElementById(described);
      if (target) return target.innerText;
    }
    let node = el.parentElement;
    for (let i = 0; i < 3 && node; i++, node = node.parentElement) {
      const text = clean(node.innerText);
      if (text && text.length < 160 && !generic.includes(text.toLowerCase())) return text;
    }
    for (let prev = el.previousElementSibling; prev; prev = prev.previousElementSibling) {
      const text = clean(prev.innerText);
      if (text && text.length > 2 && text.length < 200 && !generic.includes(text.toLowerCase())) {
        return text;
      }
    }
    return "";
  };
  const nodes = Array.from(document.querySelectorAll('input, textarea, select'));
  const fields = [];
  let index = 0;
  for (const el of nodes) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'password'].includes(type)) continue;
    if (el.disabled || el.readOnly) continue;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const marker = String(index++);
    el.setAttribute('data-autoapply-field', marker);
    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).map(o => clean(o.textContent)).filter(Boolean).slice(0, 30)
      : [];
    fields.push({
      id: marker,
      selector: `[data-autoapply-field="${marker}"]`,
      tag: el.tagName.toLowerCase(),
      type,
      label: clean(labelFor(el)),
      name: clean(el.getAttribute('name')),
      placeholder: clean(el.getAttribute('placeholder')),
      required: !!el.required,
      options,
      accept: clean(el.getAttribute('accept')),
      element_id: clean(el.getAttribute('id')),
      element_name: clean(el.getAttribute('name')),
    });
  }
  return fields;
}
"""


@dataclass
class BrowserSession:
    id: str
    job_id: int
    application_id: int
    url: str
    status: str = "open"
    paused_reason: str | None = None
    screenshot: str | None = None
    filled: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    filled_required: int = 0
    unfilled_required: list[str] = field(default_factory=list)
    unknown_required: list[str] = field(default_factory=list)
    unknown_optional: list[str] = field(default_factory=list)
    legal_blockers: list[str] = field(default_factory=list)
    context: object | None = None
    browser: object | None = None
    page: object | None = None
    playwright: object | None = None

    def summary(self) -> dict:
        return {
            "session_id": self.id,
            "job_id": self.job_id,
            "application_id": self.application_id,
            "url": self.url,
            "status": self.status,
            "paused_reason": self.paused_reason,
            "screenshot": self.screenshot,
            "filled": self.filled,
            "skipped": self.skipped,
            "filled_required": self.filled_required,
            "unfilled_required": self.unfilled_required,
            "unknown_required": self.unknown_required,
            "unknown_optional": self.unknown_optional,
            "legal_blockers": self.legal_blockers,
            "has_screenshot": bool(self.screenshot),
        }


def profile_values(data: ProfileData) -> dict[str, str]:
    name_parts = (data.full_name or "").split()
    values = {
        "first_name": name_parts[0] if name_parts else "",
        "last_name": " ".join(name_parts[1:]) if len(name_parts) > 1 else "",
        "full_name": data.full_name,
        "email": data.email,
        "phone": data.phone,
        "location": data.location,
        "city": data.location,
        "linkedin": data.linkedin,
        "github": data.github,
        "portfolio": data.portfolio or data.github,
        "website": data.portfolio or data.github,
        "headline": data.headline,
        "summary": data.summary,
        "work_authorization": data.work_authorization,
        "salary_expectation": data.salary_expectation,
        "notice_period": data.preferences.notice_period,
        "current_company": data.experience[0].employer if data.experience else "",
        "current_title": data.experience[0].title if data.experience else "",
        "country": (data.location or "").split(",")[-1].strip(),
    }
    for language in data.languages:
        key = re.sub(r"[^a-z0-9]+", "_", language.name.lower()).strip("_")
        if key and language.level:
            values[f"{key}_level"] = language.level
    for fact in data.application_facts:
        key = re.sub(r"[^a-z0-9]+", "_", (fact.key or "").lower()).strip("_")
        if key in values and not values[key] and fact.value:
            values[key] = fact.value
    return values


def _field_text(field: dict) -> str:
    return " ".join(
        part for part in (field.get("label"), field.get("name"), field.get("placeholder")) if part
    ).lower()


def _looks_legal(field: dict) -> bool:
    text = _field_text(field)
    return any(marker in text for marker in LEGAL_MARKERS)


def _looks_subscription(field: dict) -> bool:
    text = _field_text(field)
    return any(
        marker in text
        for marker in ("subscribe", "newsletter", "mailing list", "job alerts", "get alerts")
    )


def _fact_match(field_text: str, facts: list) -> tuple[str | None, str, str]:
    best: tuple[float, object] | None = None
    for fact in facts or []:
        if not getattr(fact, "value", ""):
            continue
        fact_text = f"{fact.label} {fact.key}".strip()
        score = max(
            textutils.coverage(fact_text, field_text),
            textutils.coverage(field_text, fact_text),
        )
        if best is None or score > best[0]:
            best = (score, fact)
    if best and best[0] >= 0.6:
        fact = best[1]
        return f"fact:{fact.key or fact.label}", fact.value, "Matched an imported application fact."
    return None, "", "No matching application fact."


def map_field(
    field: dict, values: dict[str, str], facts: list | None = None
) -> tuple[str | None, str, str]:
    """Deterministic field mapping. Returns (profile_key, value, reason)."""
    if field.get("type") == "file":
        return None, "", "File uploads are attached only when an approved document exists."
    text = _field_text(field)
    if not text:
        return None, "", "No usable label."
    if _looks_legal(field):
        return None, "", "Legal or consent field: must be completed by you."
    if field.get("type") in {"checkbox", "radio"}:
        return None, "", "Checkbox/radio fields are never changed automatically."

    ordered_keys = [
        ("email", ("e-mail", "email")),
        ("phone", ("phone", "mobile", "telephone")),
        ("first_name", ("first name", "given name", "forename")),
        ("last_name", ("last name", "family name", "surname")),
        ("linkedin", ("linkedin",)),
        ("github", ("github",)),
        ("portfolio", ("portfolio",)),
        ("website", ("website", "personal site", "url")),
        ("current_company", ("current company", "current employer", "company")),
        ("current_title", ("current title", "job title", "current role")),
        ("work_authorization", ("authoriz", "work permit", "visa", "right to work", "eligib")),
        ("notice_period", ("notice period", "availability", "start date")),
        ("salary_expectation", ("salary", "compensation", "expected pay")),
        ("country", ("country", "nation")),
        ("english_level", ("english level", "english proficiency")),
        ("chinese_level", ("chinese level", "chinese proficiency")),
        ("location", ("location", "city", "address", "where are you based")),
        ("full_name", ("full name", "your name", "name")),
        ("summary", ("summary", "about you", "profile", "bio", "introduce yourself")),
    ]
    noted, fact_value, fact_reason = _fact_match(text, facts or [])
    if "sponsor" in text and noted:
        return noted, fact_value, fact_reason

    missing_reason = ""
    for key, needles in ordered_keys:
        if any(needle in text for needle in needles):
            value = values.get(key, "")
            if value:
                return key, value, f"Matched label to profile field '{key}'."
            missing_reason = f"Field looks like '{key}' but your profile has no value."
            break
    if noted:
        return noted, fact_value, fact_reason
    return None, "", missing_reason or "Ambiguous field: left blank for you to complete."


def job_salary_answer(job, field: dict) -> tuple[str | None, str]:
    if job is None:
        return None, ""
    text = _field_text(field)
    if not any(word in text for word in ("salary", "compensation", "pay expectation", "expected pay")):
        return None, ""
    currency = (job.currency or "").upper()
    requested = ""
    if any(word in text for word in ("euro", "eur", "€")):
        requested = "EUR"
    elif any(word in text for word in ("usd", "dollar", "$")):
        requested = "USD"
    elif any(word in text for word in ("gbp", "pound", "£")):
        requested = "GBP"
    if requested and currency and requested != currency:
        return None, ""
    if job.salary_min is None and job.salary_max is None:
        return None, ""
    low = int(job.salary_min) if job.salary_min is not None else None
    high = int(job.salary_max) if job.salary_max is not None else None
    if field.get("type") == "number":
        value = low if low is not None else high
        return str(value), f"Used the published salary range ({currency or 'currency'})."
    if low and high:
        return (
            f"{low:,} - {high:,} {currency}".strip(),
            "Used the published salary range from the job.",
        )
    only = low or high
    return f"{only:,} {currency}".strip(), "Used the published salary."


def map_question(
    field: dict, answers: list[dict], *, min_score: float = 0.6
) -> tuple[str | None, str, str]:
    text = _field_text(field)
    best: tuple[float, dict] | None = None
    for answer in answers:
        question = answer.get("question", "")
        if not question or not answer.get("answer"):
            continue
        score = textutils.coverage(question, text)
        if best is None or score > best[0]:
            best = (score, answer)
    if best and best[0] >= min_score:
        return "answer", best[1]["answer"], f"Matched answer: {best[1]['question'][:80]}"
    return None, "", "No approved answer matches this question."


class BrowserManager:
    def __init__(self) -> None:
        self.sessions: dict[str, BrowserSession] = {}

    async def start(
        self,
        db: Session,
        *,
        job: Job,
        data: ProfileData,
        headed: bool = True,
        url: str | None = None,
        profile_key: str | None = None,
    ) -> BrowserSession:
        target = (url or job.application_url or "").strip()
        if not target:
            raise AppError("This job has no application URL. Add one before starting the browser.")
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - optional at import time
            raise AppError(
                "Playwright is not installed. Run: pip install playwright && playwright install chromium"
            ) from exc

        application = ensure_application(db, job)
        settings = get_settings()
        application.application_url = application.application_url or target
        db.commit()

        for existing in self.sessions.values():
            if existing.job_id == job.id and existing.page is not None:
                return existing

        playwright = await async_playwright().start()
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", profile_key or "default") or "default"
        profile_dir = settings.browser_profiles_dir / safe_key
        profile_dir.mkdir(parents=True, exist_ok=True)
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=not headed,
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        session = BrowserSession(
            id=uuid.uuid4().hex[:12],
            job_id=job.id,
            application_id=application.id,
            url=target,
            context=context,
            page=page,
            playwright=playwright,
        )
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(800)
        except Exception as exc:  # noqa: BLE001
            await self.close(session)
            raise AppError(f"Could not open the application page: {str(exc)[:200]}") from exc

        body = (await page.inner_text("body"))[:20000].lower()
        session.paused_reason = await self._detect_blocker(page, body)
        if session.paused_reason:
            session.status = "needs_human"

        self.sessions[session.id] = session
        await self._screenshot(session, "opened")
        log_activity(
            db,
            "browser_session_started",
            f"Opened application page for job #{job.id} in a controlled browser.",
            meta={"job_id": job.id, "session_id": session.id, "paused": bool(session.paused_reason)},
        )
        return session

    async def start_url(
        self,
        url: str,
        *,
        headed: bool = True,
        profile_key: str = "linkedin",
    ) -> BrowserSession:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover
            raise AppError(
                "Playwright is not installed. Run: pip install playwright && playwright install chromium"
            ) from exc
        settings = get_settings()
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", profile_key or "default") or "default"
        profile_dir = settings.browser_profiles_dir / safe_key
        profile_dir.mkdir(parents=True, exist_ok=True)
        playwright = await async_playwright().start()
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir), headless=not headed
        )
        page = context.pages[0] if context.pages else await context.new_page()
        session = BrowserSession(
            id=uuid.uuid4().hex[:12],
            job_id=0,
            application_id=0,
            url=url,
            context=context,
            page=page,
            playwright=playwright,
        )
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(1200)
        except Exception as exc:  # noqa: BLE001
            await self.close(session)
            raise AppError(f"Could not open the page: {str(exc)[:200]}") from exc
        session.paused_reason = await self._detect_blocker(page)
        if session.paused_reason:
            session.status = "needs_human"
        self.sessions[session.id] = session
        await self._screenshot(session, "opened")
        return session

    async def _detect_blocker(self, page, body: str | None = None) -> str | None:
        """CAPTCHA/MFA/login pause automation but do not touch the challenge.

        The user solves it manually in the visible browser, then calls recheck().
        """
        text = (body if body is not None else (await page.inner_text("body")))[:20000].lower()
        has_captcha_widget = False
        for selector in CAPTCHA_SELECTORS:
            try:
                if await page.locator(selector).count() > 0:
                    has_captcha_widget = True
                    break
            except Exception:
                continue
        if has_captcha_widget or any(marker in text for marker in CAPTCHA_MARKERS):
            return (
                "A CAPTCHA or verification step was detected and left untouched. "
                "Complete it yourself in the opened browser, then click 'I solved it / recheck'."
            )
        if any(marker in text for marker in LOGIN_MARKERS):
            return (
                "The page requires sign-in. Sign in manually in the opened browser, "
                "then click 'I solved it / recheck'."
            )
        return None

    async def recheck(self, db: Session, session: BrowserSession) -> dict:
        """Clear the pause after the user has completed a manual step."""
        if session.page is None:
            raise AppError("The browser session is not open.")
        reason = await self._detect_blocker(session.page)
        session.paused_reason = reason
        session.status = "needs_review" if reason is None and session.filled else (
            "needs_human" if reason else "open"
        )
        await self._screenshot(session, "recheck")
        log_activity(
            db,
            "browser_rechecked",
            "Rechecked the application page after manual user action."
            + ("" if reason is None else " Blocker is still present."),
            level="info" if reason is None else "warning",
            meta={"session_id": session.id, "job_id": session.job_id, "blocked": bool(reason)},
        )
        return {
            **session.summary(),
            "message": (
                "No CAPTCHA, MFA or sign-in blocker remains. You can review and submit."
                if reason is None
                else "The page still shows a verification or sign-in step. Complete it in the browser."
            ),
        }

    def require(self, session_id: str) -> BrowserSession:
        session = self.sessions.get(session_id)
        if session is None:
            raise NotFoundError("Browser session not found or already closed.")
        return session

    async def detect(self, session: BrowserSession) -> list[dict]:
        return await session.page.evaluate(FIELD_JS)

    async def fill(
        self,
        db: Session,
        session: BrowserSession,
        *,
        data: ProfileData,
        documents: list[Document],
        answers: list[dict],
        attach_documents: bool = True,
    ) -> dict:
        if session.page is None:
            raise AppError("The browser session is not open.")
        settings = get_settings()
        job = db.get(Job, session.job_id)
        values = profile_values(data)
        cv_path = next(
            (doc.file_pdf or doc.file_docx for doc in documents if doc.kind == "cv" and (doc.file_pdf or doc.file_docx)),
            None,
        )
        letter_path = next(
            (
                doc.file_pdf or doc.file_docx
                for doc in documents
                if doc.kind == "cover_letter" and (doc.file_pdf or doc.file_docx)
            ),
            None,
        )
        fact_answers = [
            {
                "question": f"{fact.label} {fact.key}".strip(),
                "answer": fact.value,
            }
            for fact in data.application_facts
            if fact.value
        ]
        all_answers = [*answers, *fact_answers]
        all_answers = [*answers, *fact_answers]
        fields = await self.detect(session)
        filled: list[dict] = []
        skipped: list[dict] = []
        filled_required = 0
        unfilled_required: list[str] = []
        unknown_required: list[str] = []
        unknown_optional: list[str] = []
        file_index = 0
        legal_blockers = await self._detect_legal(session.page)

        def mark_unknown(label: str, field: dict, reason: str) -> None:
            if field.get("required"):
                if label not in unfilled_required:
                    unfilled_required.append(label)
                if label not in unknown_required:
                    unknown_required.append(label)
            elif label not in unknown_optional:
                unknown_optional.append(label)
            skipped.append({"label": label, "reason": reason})

        for field in fields:
            selector = field["selector"]
            label = field.get("label") or field.get("name") or field.get("placeholder") or f"field {field['id']}"
            try:
                if field.get("type") == "file":
                    text = " ".join(
                        [
                            _field_text(field),
                            str(field.get("accept") or ""),
                            str(field.get("element_id") or ""),
                            str(field.get("element_name") or ""),
                        ]
                    ).lower()
                    path = None
                    if attach_documents:
                        if any(word in text for word in ("resume", "cv", "curriculum")):
                            path = cv_path
                        elif any(word in text for word in ("cover", "motivation")):
                            path = letter_path
                        elif file_index == 0:
                            path = cv_path
                        elif file_index == 1:
                            path = letter_path
                    file_index += 1
                    if path:
                        await session.page.set_input_files(selector, str(settings.data_dir / path))
                        filled.append({"label": label, "key": "document", "value": Path(path).name})
                        if field.get("required"):
                            filled_required += 1
                    else:
                        mark_unknown(
                            label,
                            field,
                            "Document attachment disabled."
                            if not attach_documents
                            else "No approved matching document.",
                        )
                    continue
                if _looks_subscription(field):
                    mark_unknown(label, field, "Newsletter/subscription field ignored.")
                    continue
                salary_value, salary_reason = job_salary_answer(job, field)
                if salary_value:
                    await session.page.fill(selector, salary_value)
                    filled.append(
                        {"label": label, "key": "job_salary_range", "value": salary_value[:80]}
                    )
                    if field.get("required"):
                        filled_required += 1
                    continue
                field_text = _field_text(field)
                if any(word in field_text for word in ("salary", "compensation", "expected pay")):
                    profile_salary = (data.salary_expectation or "").upper()
                    requested_currency = ""
                    if any(word in field_text for word in ("eur", "euro", "€")):
                        requested_currency = "EUR"
                    elif any(word in field_text for word in ("usd", "dollar", "$")):
                        requested_currency = "USD"
                    elif any(word in field_text for word in ("gbp", "pound", "£")):
                        requested_currency = "GBP"
                    if requested_currency and requested_currency not in profile_salary:
                        mark_unknown(
                            label,
                            field,
                            f"Salary currency mismatch; add a {requested_currency} expectation or use the job range.",
                        )
                        continue
                if field.get("tag") == "select":
                    if _looks_legal(field):
                        if label not in legal_blockers:
                            legal_blockers.append(label)
                        mark_unknown(label, field, "Legal select requires your action.")
                        continue
                    key, value, reason = map_field(field, values, data.application_facts)
                    if key is None or not value:
                        key, value, reason = map_question(field, answers)
                    if key is None or not value:
                        key, value, reason = map_question(field, fact_answers)
                    if key and value:
                        options = field.get("options") or []
                        needle = value.lower().strip()
                        matches = [
                            option
                            for option in options
                            if option.lower().strip() == needle
                            or needle in option.lower()
                            or option.lower() in needle
                        ]
                        if len(matches) == 1:
                            await session.page.select_option(selector, label=matches[0])
                            filled.append({"label": label, "key": key, "value": matches[0]})
                            if field.get("required"):
                                filled_required += 1
                            continue
                    mark_unknown(label, field, reason or "No matching select option.")
                    continue
                if field.get("type") in {"checkbox", "radio"}:
                    if _looks_legal(field):
                        if label not in legal_blockers:
                            legal_blockers.append(label)
                    mark_unknown(label, field, "Left unchanged by design.")
                    continue
                key, value, reason = map_field(field, values, data.application_facts)
                if key is None and field.get("tag") == "textarea":
                    key, value, reason = map_question(field, answers)
                    if key is None and not any(
                        marker in _field_text(field)
                        for marker in (
                            "tell us",
                            "describe",
                            "example",
                            "why",
                            "how did",
                            "share",
                            "explain",
                            "walk us",
                        )
                    ):
                        key, value, reason = map_question(field, fact_answers, min_score=0.8)
                if key is None or not value:
                    mark_unknown(label, field, reason)
                    continue
                await session.page.fill(selector, value)
                filled.append({"label": label, "key": key, "value": value[:80]})
                if field.get("required"):
                    filled_required += 1
            except Exception as exc:  # noqa: BLE001
                mark_unknown(label, field, f"Could not fill: {str(exc)[:120]}")
        session.filled = filled
        session.skipped = skipped
        session.filled_required = filled_required
        session.unfilled_required = list(dict.fromkeys(unfilled_required))
        session.unknown_required = list(dict.fromkeys(unknown_required))
        session.unknown_optional = list(dict.fromkeys(unknown_optional))
        session.legal_blockers = list(dict.fromkeys(legal_blockers))
        session.status = "needs_review"
        await self._screenshot(session, "filled")
        log_activity(
            db,
            "browser_form_filled",
            f"Filled {len(filled)} field(s); skipped {len(skipped)}. Nothing was submitted.",
            meta={"job_id": session.job_id, "session_id": session.id},
        )
        return session.summary()

    async def submit(
        self,
        db: Session,
        session: BrowserSession,
        *,
        confirm: bool,
        typed_confirmation: str,
        automated: bool = False,
    ) -> dict:
        if not automated and (not confirm or typed_confirmation.strip().upper() != "SUBMIT"):
            raise UnsafeOperation(
                "Submission requires the confirmation checkbox and typing SUBMIT. Nothing was submitted."
            )
        if session.page is None:
            raise AppError("The browser session is not open.")
        page = session.page
        blocker = await self._detect_blocker(page)
        if blocker:
            session.paused_reason = blocker
            session.status = "needs_human"
            raise UnsafeOperation(
                f"{blocker} Nothing was submitted; solve it manually and try again."
            )
        session.paused_reason = None
        body_before = (await page.inner_text("body"))[:20000].lower()
        legal = await self._detect_legal(page)
        session.legal_blockers = list(dict.fromkeys([*session.legal_blockers, *legal]))
        if legal:
            raise UnsafeOperation(
                "The page contains legal declarations, consent or background-check terms. "
                "Review and complete those yourself, then submit manually in the browser."
            )
        button = page.locator(
            "button[type=submit], input[type=submit], "
            "button:has-text('Submit'), button:has-text('Apply'), button:has-text('Send')"
        )
        if await button.count() == 0:
            raise UnsafeOperation(
                "No submit button was found. Complete the form manually in the opened browser."
            )
        try:
            await button.first.click(timeout=10000)
        except Exception as exc:  # noqa: BLE001
            raise AppError(f"Submit click failed: {str(exc)[:200]}") from exc
        await page.wait_for_timeout(3500)
        body_after = (await page.inner_text("body"))[:20000].lower()
        url_after = page.url.lower()
        verified = any(marker in body_after for marker in SUCCESS_MARKERS) or any(
            marker in url_after
            for marker in ("/thank-you", "/thank_you", "/success", "success?", "confirmation", "submitted=")
        )
        await self._screenshot(session, "after_submit")
        if verified:
            application = ensure_application(db, db.get(Job, session.job_id))
            application.status = "submitted"
            application.applied_at = application.applied_at or utcnow()
            application.submission_confirmed_at = utcnow()
            job = db.get(Job, session.job_id)
            if job:
                job.status = "submitted"
            from app.db.models import ApplicationEvent

            db.add(
                ApplicationEvent(
                    application_id=application.id,
                    status="submitted",
                    note=(
                        "Submitted automatically under Autonomy settings after safety preflight."
                        if automated
                        else "Submitted in the controlled browser with explicit user confirmation."
                    ),
                )
            )
            db.commit()
            session.status = "submitted"
            log_activity(
                db,
                "application_submitted_automatically" if automated else "application_submitted",
                (
                    f"Application for job #{session.job_id} submitted automatically after safety preflight."
                    if automated
                    else f"Application for job #{session.job_id} submitted and success page observed."
                ),
                meta={
                    "job_id": session.job_id,
                    "session_id": session.id,
                    "automated": automated,
                },
            )
            return {
                **session.summary(),
                "verified": True,
                "message": "Submission detected. Application marked as submitted.",
            }
        session.status = "unverified"
        log_activity(
            db,
            "submission_unverified",
            f"Submit was clicked for job #{session.job_id} but no success confirmation was observed.",
            level="warning",
            meta={"job_id": session.job_id, "session_id": session.id},
        )
        return {
            **session.summary(),
            "verified": False,
            "message": (
                "The submit button was clicked, but no reliable success confirmation was detected. "
                "The application was NOT marked as submitted. Check the page and update the tracker manually."
            ),
        }

    async def _detect_legal(self, page) -> list[str]:
        try:
            body = (await page.inner_text("body"))[:20000].lower()
        except Exception:  # noqa: BLE001
            return []
        return [marker for marker in LEGAL_BLOCK_MARKERS if marker in body]

    async def _screenshot(self, session: BrowserSession, label: str) -> None:
        settings = get_settings()
        try:
            filename = f"{session.id}-{label}.png"
            path = safe_join(settings.screenshots_dir, filename)
            await session.page.screenshot(path=str(path), full_page=False)
            session.screenshot = str(path.relative_to(settings.data_dir))
        except Exception as exc:  # noqa: BLE001
            log.warning("Screenshot failed: %s", exc)

    def screenshot_path(self, session_id: str) -> Path:
        session = self.require(session_id)
        if not session.screenshot:
            raise NotFoundError("No screenshot is available for this session.")
        settings = get_settings()
        path = (settings.data_dir / session.screenshot).resolve()
        if settings.screenshots_dir.resolve() not in path.parents or not path.exists():
            raise NotFoundError("Screenshot file is missing.")
        return path

    async def close(self, session: BrowserSession) -> None:
        try:
            if session.context is not None:
                await session.context.close()
        except Exception:
            pass
        try:
            if session.playwright is not None:
                await session.playwright.stop()
        except Exception:
            pass
        session.status = "closed"
        self.sessions.pop(session.id, None)


manager = BrowserManager()
