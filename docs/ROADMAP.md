# Roadmap and phase status

The specification requires incremental delivery with tests passing before moving on. This
release implements Phases 0–6 as a working local MVP. Items marked **Remaining** are honest
gaps, not scaffolded placeholders.

## Phase 0 — Repository inspection and plan

**Done.** The repository contained only the specification. Stack chosen per recommendation:
Python 3.11+/FastAPI/SQLAlchemy 2/Pydantic v2/Alembic, React + TypeScript (Vite), Playwright,
SQLite. Assumptions:

- single local Windows user, loopback-only API;
- no Redis/Celery; asyncio worker;
- no LangGraph; explicit service workflow is sufficient;
- deterministic fallbacks are first-class so the app works with no paid model;
- 6 GB VRAM means model choice is user-configured, never hard-coded.

## Phase 1 — Foundation

**Done.** Backend/frontend skeleton, SQLAlchemy models, Alembic initial migration, profile
CRUD + import + verification, job CRUD + URL/manual/CSV/JSON import, deduplication, dashboard,
activity log, filters, responsive UI, environment template, Git hygiene.

Remaining: multi-profile support is intentionally out of scope for release 1.

## Phase 2 — AI provider layer

**Done.** Common `AIProvider` protocol; OpenAI-compatible, Ollama, native Anthropic and demo
providers; provider registry/router; per-task routing; explicit fallback with activity log;
local-only remote-call refusal; keyring-backed secrets; connection tests with latency; mock
endpoint/tool-use tests; error mapping for auth, 429, timeout, 404, 5xx, context and bad JSON;
one structured-output repair attempt.

Remaining: per-provider token/cost accounting is only available where a vendor returns usage;
no automatic model discovery (users type the model ID by design).

## Phase 3 — Job analysis

**Done.** Heuristic + AI requirement extraction, skill taxonomy, section parsing, minimum
years, education/certifications, work authorization/location, application questions; fit
scoring from explicit evidence with configurable normalised weights; evidence/weak/missing/
unknown sections; recommendation label; deterministic bulk analysis; shortlisting/rejection;
duplicate detection tests; unknown facts never fabricated.

Remaining: no learned calibration of scores; salary and seniority matching are heuristic;
ATS-specific API connectors (Greenhouse/Lever feeds) are not yet implemented.

## Phase 4 — Document generation

**Done.** CV import from PDF/DOCX, unverified extraction with user review, master profile
preserved; tailored CV, cover letter and answer drafts; grounding validator drops invented
roles, skills, education, certifications and numeric claims; change summaries and issues;
edit/regenerate/compare versions; DOCX and PDF export; draft→approved transition; only
approved documents attach to applications; provider/model/prompt metadata stored.

Remaining: no visual template gallery or user-editable DOCX templates yet; DOCX/PDF layout is
a clean built-in template. "Compare versions" is available through version history and
downloads rather than a side-by-side diff UI.

## Phase 5 — Browser-assisted applications

**Done.** Persistent Playwright profile; deterministic DOM field detection/mapping; fills only
reliable identity/contact/link/company/links/authorization/salary fields; approved CV/cover
letter uploads; leaves selects/checkboxes/radios/passwords/ambiguous/legal fields alone;
screenshots and fill/skip summaries; CAPTCHA/MFA/sign-in pause with manual solve + recheck;
legal-declaration submission refusal; explicit checkbox + typed `SUBMIT`; success-state
verification before marking submitted; mock-page automated tests.

Remaining: complex JS ATS widgets (custom comboboxes, multi-step wizards) may need manual
completion; no CAPTCHA solving by design; no auto-login.

## Phase 6 — Tracking and polish

**Done.** Application lifecycle with events, dates, documents, notes, next action; dashboard
metrics including interviews/offers; recent activity; provider status; data export/delete;
error/empty/loading states; Windows documentation; security/architecture/provider docs.

Remaining: interview reminders/calendar export, email/correspondence integration (explicitly
future), CSV export of the tracker, side-by-side document diffs, packaged installer.

## Phase 7 — Resume-driven discovery, startup radar and outreach

**Done.** Criteria derived from the verified profile; saved searches with public
Remotive/Remote OK/Arbeitnow/We Work Remotely feeds; scheduled runs with configurable
intervals, random polite jitter, per-domain pacing and request budgets, exponential backoff,
source health and per-source disable reasons; local criteria filtering and deduplication;
user-driven LinkedIn/Wellfound/Indeed/Welcome to the Jungle links (no scraping); optional
Google Jobs through SerpAPI; bulk URL import; external employer/ATS apply URL resolution with
redirect audit trails, canonical listing URLs, company careers/board URLs and
QUICK_APPLY/APPLY_EXTERNALLY/UNKNOWN evidence; global-remote eligibility extraction with
explicit uncertainty, country/timezone/sponsorship evidence; automatic atomic
`data/exports/jobs.csv` upsert with stable columns and dated snapshots; TechCrunch/Hacker
News funding radar with round/date filters; startup watchlist and Greenhouse/Lever/Ashby
public-board import; job startup/funding tags; contacts with one-page public email discovery;
grounded `outreach_email` drafts with opt-out enforcement; approval gate; typed `SEND`; SMTP
from the user's mailbox with keyring secret, daily limit, duplicate protection and audit
history; 187 passing tests.

Autopilot adds scheduled search execution, fit/relevance/eligibility shortlisting, draft
document preparation, optional auto-approval of clean grounded drafts and a ready-to-apply
state. It never auto-submits applications or auto-sends email.

Remaining: reply/inbox integration, Workable/SmartRecruiters ATS adapters, paid funding-data
providers, follow-up sequencing (still approval-only), richer outreach personalization from
company news, and configurable CSV column subsets.

## Definition-of-done checklist

| # | Requirement | Status |
| --- | --- | --- |
| 1 | Runs locally on Windows with documented commands | Done |
| 2 | Create/edit a verified candidate profile | Done |
| 3 | Add/import a job and view structured requirements | Done |
| 4 | Configure an OpenAI-compatible custom base URL/key/model | Done |
| 5 | OpenRouter and Ollama configurable without code changes | Done |
| 6 | Claude via native adapter or compatible gateway | Done |
| 7 | Different models per extraction/matching/writing task | Done |
| 8 | Fit score with evidence and missing requirements | Done |
| 9 | Generate/export tailored CV and cover letter | Done |
| 10 | Open mock/real page, fill known fields, pause for review | Done |
| 11 | No submission without explicit confirmation | Done |
| 12 | Status and document versions persist across restarts | Done |
| 13 | Tests pass and setup/security documentation complete | Done |
| 14 | Resume-derived search imports permitted remote jobs, with LinkedIn as a manual search link | Done |
| 15 | Recently funded startup radar, watchlist and ATS import | Done |
| 16 | Founder/HR outreach drafts grounded in the profile | Done |
| 17 | Email requires approval + typed SEND; SMTP secret never exposed; send audit kept | Done |
| 18 | No email is sent automatically or in bulk | Done |
| 19 | Scheduled discovery with jitter, pacing, budgets, backoff and source health | Done |
| 20 | Employer/ATS external apply URL resolution and route evidence | Done |
| 21 | Global remote eligibility with explicit uncertainty | Done |
| 22 | Automatic atomic jobs.csv upsert and dated snapshots | Done |

## Suggested next increments

1. **Email inbox integration** — IMAP/OAuth read-only classification of recruiter mail and
   replies into application/outreach events; human-approved responses only.
2. **More ATS adapters** — Workable, SmartRecruiters, Personio public feeds; per-source rate
   and terms documentation.
3. **Browser mapping v2** — accessible-name matching, custom combobox support, per-site
   mapping profiles that the user can review and save.
4. **Document templates** — user-supplied DOCX templates with placeholder validation and
   multi-style previews.
5. **PostgreSQL deployment profile** — containerised option, authenticated API, optional
   scheduled encrypted backups.
6. **Analytics** — funnel/outreach metrics and score calibration against outcomes (local only).


