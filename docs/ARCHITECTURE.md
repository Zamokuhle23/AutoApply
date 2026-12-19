# Architecture

## Design principle

The platform owns the workflow. AI models provide bounded capabilities behind one stable
interface. No business service imports a provider SDK, and no model can execute a tool or
touch the browser. All state transitions, validation and user approvals are implemented in
deterministic Python code.

## Runtime topology

```
┌────────────────────────────── Browser (React + TypeScript) ──────────────────────────────┐
│ Dashboard · Jobs · Profile · Documents · Applications · Providers · Logs                 │
└───────────────────────────────────────┬──────────────────────────────────────────────────┘
                                        │ /api (JSON; Vite proxy in dev)
┌───────────────────────────────────────▼──────────────────────────────────────────────────┐
│ FastAPI (127.0.0.1:8000)                                                                  │
│  routers → services → SQLAlchemy (SQLite now, PostgreSQL compatible)                      │
│          ↘────────────→ AIRouter ─→ ai/providers (OpenAI-compatible / Ollama / Claude)   │
│          ↘────────────→ BrowserManager ─→ Playwright persistent Chromium profile          │
│  workers/scheduler: periodic refresh of saved job URLs (no auto-submissions)              │
└───────────────────────────────────────────────────────────────────────────────────────────┘
        data/autoapply.db · data/documents · data/screenshots · data/browser_profiles
```

## Request flow: job to application

1. **Discovery** (`services/discovery`)
   - URL import: `validate_http_url` blocks non-HTTP and private/loopback targets (SSRF
     guard), fetches one page, strips scripts/nav, extracts title/company/location/salary.
   - Manual and CSV/JSON import use the same normaliser.
   - `create_job` canonicalises the URL, removes tracking params, and deduplicates by
     `(source, source_job_id)`, canonical URL, exact company/title/location key, then a
     similarity ratio ≥ 0.9 fallback. Duplicates merge missing fields instead of duplicating.
2. **Extraction** (`services/job_parser` + `ai/prompts`)
   - Deterministic section detection finds requirements, preferred items, responsibilities,
     skills from a curated taxonomy, years, education/certifications, questions and special
     instructions.
   - If a provider is routed for `job_extraction`, the model receives prompts built with
     `wrap_untrusted()`; the result is schema-validated, then merged with heuristics so an
     empty AI field never loses deterministic data. On any provider error, heuristics win
     and the fallback is logged.
3. **Matching** (`services/matching`)
   - The score is computed in Python from explicit evidence: skill overlap (canonical +
     aliases), mandatory-requirement coverage, years (explicit or derived from month-level
     date unions), education, location/work mode, seniority, and preferred requirements.
   - Weights are configurable and normalised. Missing mandatory items and unknowns are
     returned **next to** the score. Unknowns never become fabricated evidence.
   - An optional `job_fit` model call may rewrite only the narrative summary; it cannot
     change the score or evidence.
4. **Documents** (`services/documents`)
   - Generation uses the verified profile JSON plus structured job requirements. Three
     separable drafts: CV, cover letter, answers.
   - `grounding.validate_content` compares generated experience entries to profile entries,
     restores exact employers/titles/dates, drops invented roles, unsupported skills,
     unsupported education/certifications, and bullets containing unverified numbers.
     Cover letters and answers are flagged for user review when claims need confirmation.
   - Drafts are exported to DOCX (python-docx) and PDF (ReportLab) into `data/documents/`,
     versioned per job+kind. Editing returns a document to draft; approval is a separate
     explicit action. Only approved job documents can be attached to an application.
5. **Browser assistance** (`services/browser`)
   - `BrowserManager` owns in-memory Playwright sessions with a persistent on-disk profile.
   - Field detection runs a DOM script that assigns stable `data-autoapply-field` markers and
     collects label/name/placeholder/type/options.
   - Mapping is deterministic and conservative: identity/contact/links/company/title/
     authorization/notice/salary fields only; selects, checkboxes, radios, password and
     legal/consent fields are skipped. Question textareas use only approved, confirmed
     answers. File inputs accept only approved CV/cover-letter exports.
   - CAPTCHA, MFA or sign-in detect a pause. The challenge is left untouched; the user
     solves it in the visible browser and clicks **recheck**. Filling other fields still
     works in the meantime.
   - Submission requires `confirm=true` **and** typed `SUBMIT`, re-checks for blockers, clicks
     submit, then looks for a success marker in URL/body. Without a reliable success state the
     application is **not** marked submitted.
6. **Tracking** (`services/applications`)
   - One application row per job with status events, attached approved documents, notes,
     next action, `applied_at` and `submission_confirmed_at`. Marking `submitted` requires
     explicit confirmation even for manual updates.

## Database schema

| Table | Purpose |
| --- | --- |
| `candidate_profiles` | Single master profile JSON, verified flag, import provenance |
| `jobs` | Normalised listing, raw source, requirements JSON, fit JSON, dedupe keys, status |
| `documents` | Draft/approved versions per job and kind, content JSON, text, exports, issues, provider metadata |
| `applications` | Lifecycle state, attached approved docs, answers, notes, applied timestamps |
| `application_events` | Append-only status history |
| `provider_configs` | Non-secret provider settings + secret *reference* only |
| `app_settings` | Routing, scoring weights, local-only flag, SMTP settings (key/value JSON) |
| `saved_searches` | Resume-derived criteria, enabled sources, last run result |
| `funding_signals` | Parsed funding headlines (company/round/amount/source URL), watched flag |
| `company_watchlist` | Companies watched for ATS imports, resolved ATS type/slug |
| `contacts` | Founder/HR/recruiter contacts with company, email, optional job link |
| `outreach` | Approved-only email drafts, status, provider metadata, send timestamps/message ID |
| `activity_logs` | Operational events with metadata; never prompts or secrets |

JSON columns keep nested profile/document/requirements structures portable between SQLite
and PostgreSQL while preserving a small, explicit relational core.

## Discovery and startup radar

```
Profile (verified) ──▶ build_criteria(): titles, skills, role families, locations, remote
                       │
Saved search ──▶ source runner ──▶ Remotive / RemoteOK / Arbeitnow / WWR feeds
                       │           └─ watched companies → Greenhouse/Lever/Ashby boards
                       ▼
             local criteria filter + in-batch dedupe
                       ▼
             create_job() → dedupe (source ID/URL/similarity)
                       ▼
             funding tag (company match) → heuristic parse → deterministic match
```

- LinkedIn, Wellfound, Indeed, Welcome to the Jungle and Google are **link builders** only;
  no scraper, login or anti-bot bypass exists for them.
- `refresh_funding` parses public TechCrunch RSS and Hacker News funding stories into
  `funding_signals`. "Watch + import jobs" resolves a public ATS board using slug variants and
  imports its postings; unresolved companies remain on the watchlist for a manual slug.
- Source failures are isolated: one blocked/broken source adds a note and the run continues.

### Scheduling layer

`workers/scheduler.py` polls every minute for due saved searches, applies random jitter,
runs one search at a time, and reschedules with interval + jitter. Failures use exponential
backoff capped at 24 h. Per-source health (status, failures, last error, next attempt) is
persisted on `saved_searches.source_health`; sources marked disabled in settings are skipped.
`DomainThrottle` enforces per-domain minimum spacing, jitter and a per-run request budget,
and records `Retry-After` blocks. The same throttle is used by feeds, funding lookups, ATS
boards and URL resolution. Disabling a source is stored with a reason.

### Route resolution and eligibility

`services/discovery/route.py` fetches the listing with ordinary redirects only, parses
canonical links, JSON-LD JobPosting data and apply links, ranks candidates (known ATS and
apply text win; ties across hosts become ambiguous), optionally verifies one external link,
and stores the final external apply URL, employer careers/board URL, redirect chain, route
evidence and status. Quick Apply requires source metadata, never an "Easy Apply" phrase.
`services/discovery/eligibility.py` extracts worldwide/regional/country-specific/not-remote/
unknown status plus countries, timezone and sponsorship evidence; a remote listing with no
statement remains `unknown`.

### CSV export

`services/exports/csv_export.py` rebuilds `data/exports/jobs.csv` atomically after discovery,
startup import, bulk URL import and bulk analysis. One row per stable job ID gives idempotent
upserts; `csv` handles quoting of commas, quotes and newlines; empty/missing values remain
empty. Snapshots are timestamped copies. CSV never includes keys, cookies or SMTP secrets.

### Autopilot

`services/automation` runs after discovery and on demand. It selects jobs by fit score,
technical-title relevance and eligibility (country scopes must match the profile for
country-specific roles), marks them shortlisted, and prepares draft documents for the top
batch. It never approves documents or submits applications, and every AI draft still goes
through grounding validation. Scheduled searches are enabled from the same settings, so the
worker keeps the pipeline running without manual searches.

### Autonomy layer

`services/autonomy` implements the per-user Autonomy settings and the application runner. It
opens a controlled browser, fills verified fields, records required/unknown/legal field state,
and only submits when enabled and all safety predicates pass. Legal/consent attestations,
CAPTCHA/MFA, unknown required fields and unapproved documents are hard stops. Every decision
is written to the activity log; successful submissions still require an observed success
state.

## Outreach

```
Contact (manual or public page scan)
        │
Job ────┼──▶ generate_draft() ──▶ outreach_email provider or deterministic fallback
        │        ├─ verified profile + job context (untrusted wrapped)
        │        ├─ opt-out line enforced
        │        └─ numeric claims checked against profile
        ▼
     draft → [user edits] → approve (flags must be clear) → checkbox + typed SEND
        ▼
     SMTP (user's mailbox; keyring secret) → sent/failed record + activity log
```

Drafts and sends are never automatic. A daily limit and duplicate-to-same-contact/job check
are enforced in code; sent rows are retained as an audit trail. No HTTP email API, tracking
pixels or bulk sending is used.

## AI provider layer

```
services ──(task name + messages + Pydantic schema)──▶ AIRouter
                                                      ├─ resolve task override → default
                                                      ├─ privacy guard (local-only / remote allowed)
                                                      ├─ build provider from DB row + keyring secret
                                                      ├─ bounded retry (timeouts/5xx only)
                                                      └─ explicit fallback (logged activity event)
                                                              ▼
                                     AIProvider protocol: generate_text / generate_structured / health_check
                                     providers/openai_compatible.py · ollama.py · anthropic.py · demo.py
```

- `generate_structured` prompts for schema JSON, requests native JSON-schema mode, falls back
  to plain JSON when an endpoint rejects `response_format`, validates with Pydantic, and
  performs exactly **one** repair attempt before surfacing a useful error.
- Rate limits are never retried endlessly; auth/model-not-found/context errors fail fast.
  Only timeouts and server/connection failures get a second attempt.
- Fallback is a deliberate user setting. Every fallback writes a warning activity entry with
  primary/fallback names and locality, so a cloud fallback is visible.
- Local-only mode is enforced before constructing the provider, so no HTTP call can occur.

## Background worker

A lightweight asyncio loop (no Redis/Celery) periodically re-checks saved HTTP job URLs,
fills only missing fields and updates `last_checked`. It is disabled with
`AUTOAPPLY_ENABLE_SCHEDULER=false` and never submits anything.

## Extension points

- **New AI provider**: implement the three-method `AIProvider` protocol in
  `app/ai/providers/`, register its kind in `providers/__init__.py` and the UI kind list.
  Business services need no changes.
- **New job source**: add a module under `services/discovery/` that returns the normalised
  job dict, then call `create_job`. Respect terms, rate limits and access controls.
- **New document template/export**: enrich `services/documents/export.py`; versioning,
  grounding and approval remain unchanged.
- **PostgreSQL**: set `AUTOAPPLY_DATABASE_URL`; run Alembic migrations; no model changes
  expected (JSON is portable, no SQLite-only SQL is used).

## Trade-offs

- Heuristic extraction is less nuanced than a strong model but keeps the app usable offline
  and provides a deterministic baseline for AI results.
- Scores are explainable estimates, not calibrated hiring probabilities.
- Browser mapping intentionally leaves ambiguous fields blank to satisfy the
  no-fabrication rule; manual completion is expected.
- Single-user local deployment avoids auth complexity; binding to localhost is the security
  boundary. Add authentication before exposing the API beyond loopback.
