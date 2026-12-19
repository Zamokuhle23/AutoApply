# AutoApply — local-first autonomous job search platform

AutoApply is a locally hosted workspace that turns your verified resume into job searches,
finds and tracks jobs, explains how well they fit, drafts tailored documents, assists with
application forms in a controlled browser, surfaces **recently funded startups**, and drafts
**founder/HR emails** you approve and send from your own mailbox. The workflow belongs to the
application. AI models are interchangeable, bounded helpers — never the orchestrator.

```
resume → saved search → public feeds/ATS + manual LinkedIn search
       → extract requirements → evidence-based match → shortlist
       → tailored CV / cover letter / answers → user approves
       → controlled browser fill → user reviews & explicitly submits → track
       → startup radar → approved founder/HR outreach → log
```

## What works today

| Area | Capability |
| --- | --- |
| Profile | One structured master profile, CV upload plus optional about-me/cover-letter upload, verified application-fact bank, editable cover-letter context, explicit verification gate, export |
| Discovery | Resume-derived saved searches with schedules, polite jitter, per-domain pacing/budgets and backoff; public Remotive/Remote OK/Arbeitnow/We Work Remotely/Himalayas/Jobicy feeds; Greenhouse/Lever/Ashby/Workable/Recruitee watchlists and public career pages; optional Google Jobs via SerpAPI; LinkedIn/Wellfound/Indeed/Welcome to the Jungle manual links; bulk URL import |
| Routes & eligibility | Canonical listing URL, employer/ATS external apply URL resolution, QUICK_APPLY / APPLY_EXTERNALLY / UNKNOWN with evidence, global-remote eligibility with country/timezone/sponsorship restrictions and explicit uncertainty |
| Startups | Funding radar from public TechCrunch/Hacker News stories, round/date filters, watchlist, public Greenhouse/Lever/Ashby/Workable/Recruitee ATS import, startup/funding tags on jobs |
| CSV pipeline | Automatic atomic `data/exports/jobs.csv` upsert after discovery/processing, stable columns, dated snapshots, download/rebuild API |
| Autopilot | Schedules searches, auto-shortlists by fit/title/eligibility, prepares CV/cover-letter/answer drafts, optionally auto-approves clean drafts and marks jobs ready |
| Autonomy | Per-user toggles for field filling, approved-document attachment, auto-submit, CAPTCHA handling and unknown fields; auto-submit is off by default and gated by strict preflight |
| Outreach | Manual contacts + one-page public email scan; grounded founder/HR drafts; approval gate; typed `SEND`; SMTP from your own mailbox; daily limit and send log |
| Founder Outreach | CSV/XLSX startup import, automatic/manual column mapping, founder/company-inbox/team classification, funding-date/batch handling, duplicate-safe contacts, campaign defaults, preserved audit rows, evidence-backed website research, fact/evidence review and approval, opportunity matching/scoring, personalized draft email generation, quality gates, SMTP/Gmail sending, queue/campaign controls, suppression/unsubscribe, manual reply/bounce tracking and analytics (Phases 1–5) |
| Analysis | Deterministic requirement extraction, explainable 0–100 fit score with evidence, gaps and unknowns; configurable weights |
| AI | Provider-agnostic interface: OpenAI-compatible endpoints, Ollama, native Anthropic Claude, optional OpenCode Go, offline demo; per-task routing, explicit fallback, local-only mode |
| Documents | Tailored CV, cover letter, draft answers; grounding validation strips unsupported claims; DOCX + PDF export; version history; approval gate |
| Browser | Playwright persistent profile, deterministic field mapping, approved document upload, screenshots, review pause, final typed `SUBMIT` confirmation, observed-success check |
| Tracking | Application lifecycle with timestamped status history, documents, notes, next action |
| Privacy | Local SQLite, keyring/file secrets never returned to the UI, activity logs without prompts or keys, data export/delete |
| Safety | No automatic submission or emailing; CAPTCHA/MFA/legal consent left untouched for the user; protected sites are not scraped; job text treated as untrusted data against prompt injection |

The platform is fully usable **without any paid AI provider**: extraction, matching,
document drafting and browser mapping all have deterministic fallbacks.

## Quick start (Windows)

```powershell
cd C:\Users\zamok\AUTOAPPLY

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m playwright install chromium

cd app\frontend
npm install
npm run build
cd ..\..

python run.py
```

Open <http://127.0.0.1:8000>. API docs: <http://127.0.0.1:8000/docs>.

See [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md) for troubleshooting and an
optional Ollama setup.

### Development mode

Run the API and Vite separately:

```powershell
.\.venv\Scripts\python.exe run.py          # terminal 1
cd app\frontend; npm run dev               # terminal 2 → http://localhost:5173
```

Vite proxies `/api` to the local backend.

## First-run workflow

1. **Profile** — import a CV or fill fields manually. Review each extracted fact, then
   tick the confirmation box and **Verify profile**. Matching/generation stay locked until
   then.
2. **AI providers** (optional) — add e.g. Ollama or OpenRouter, test the connection, choose
   a default and per-task providers. Turn on local-only mode if you never want remote calls.
3. **Discovery / Autopilot** — create a scheduled search from your resume, then enable Autopilot to shortlist and prepare drafts automatically. Feeds are
   paced per domain with jitter, budgets and backoff; review source health. Use the
   LinkedIn/Indeed/Wellfound links for manual finds, or optional Google Jobs via SerpAPI.
4. **Routes & CSV** — resolve employer/ATS apply URLs and review Quick Apply vs external,
   global/regional eligibility, and ambiguous links. `data/exports/jobs.csv` is updated
   automatically; download it or make a dated snapshot.
5. **Startups** — refresh funding news, watch recently funded companies and import their
   public ATS jobs.
6. **Jobs** — add or import a posting, then **Analyze fit** to extract requirements and score
   them against the profile; filter by route and eligibility.
7. **Documents** — generate drafts, review them, resolve any grounding notes, **Approve**.
8. **Browser** — open the controlled browser, fill known fields, complete CAPTCHA/MFA
   yourself, click **I solved it / recheck**, review the form, then type `SUBMIT`.
9. **Outreach** — for high-interest startups, add a founder/HR contact, generate a grounded
   email, resolve flags, approve, then type `SEND` to send via your own SMTP mailbox.
10. **Applications** — track status, notes and history. Manual submissions can be recorded
    with the same explicit confirmation.

## Safety guarantees

- Nothing is submitted automatically, ever. Submission requires a UI checkbox **and**
  typing `SUBMIT`; the app only records "submitted" after observing a success state.
- CAPTCHA, MFA, sign-in and legal/consent/background-check declarations are never solved,
  clicked or agreed to. They pause automation and are left for the user.
- Generated documents may reorganise and rephrase only facts present in the profile.
  Unsupported employers, dates, skills, education, certifications and numeric claims are
  removed or flagged before approval.
- Remote provider use is visible in Settings and blocked entirely in local-only mode.
  Fallback is explicit and logged; it is never silent.
- Job descriptions and web pages are untrusted input. Prompts wrap them in data delimiters
  with anti-injection rules, and models cannot call tools or execute browser actions.
- LinkedIn and similar protected sites are opened as **user-driven search links**. They are
  never scraped; no login, CAPTCHA, paywall or anti-bot measure is bypassed.
- Emails are never sent automatically or in bulk. A draft needs an explicit **Approve** and a
  typed `SEND`, uses your own SMTP mailbox, enforces a daily limit, and keeps an audit record.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Current result: **187 passed** (unit + integration + Playwright mock-page tests). The browser
tests skip automatically when Playwright/Chromium is unavailable.

Coverage highlights: mocked OpenAI-compatible endpoint (incl. invalid JSON repair, rate
limit, auth, timeout, 404, 5xx, unsupported `response_format`), mocked Anthropic tool-use,
explicit fallback, local-only enforcement, secret non-disclosure, deduplication, unknown
facts not fabricated, grounding rejection, DOCX/PDF output, draft-vs-approved attachment,
submission confirmation, CAPTCHA pause+manual resume, resume-derived criteria, mocked
job-feed/ATS parsing, Google Jobs API parsing, funding-headline parsing/deduplication,
startup import, global eligibility/uncertainty, apply-route extraction (ATS/portal/ambiguous),
CSV Unicode/quoting/upserts/snapshots, scheduling/backoff/source health/request budgets,
SMTP gates
(approve → typed `SEND`), daily limits, duplicate-send protection, contact validation and
public-email extraction, upload/path-traversal and prompt-injection checks.

## Project layout

```
app/
  api/routes/        FastAPI routers (dashboard, profile, jobs, discovery,
                     startups, matching, documents, applications, outreach,
                     providers, browser, settings)
  core/              config, errors, logging/redaction, secrets, upload safety
  db/                SQLAlchemy models + session
  schemas/           Pydantic v2 contracts
  ai/
    base.py          provider protocol
    router.py        task routing, retries, explicit fallback, local-only guard
    providers/       OpenAI-compatible, Ollama, Anthropic, demo
    prompts/         versioned prompt templates + safety rules
  services/          discovery (criteria/sources/funding/runner/route/eligibility/
                     throttle), exports (CSV), job parsing,
                     matching, documents, browser, applications, outreach,
                     profile, activity, settings
  workers/           lightweight scheduled job refresh
  frontend/          React + TypeScript (Vite) single-page app
migrations/          Alembic environment + schema migrations through discovery/CSV
tests/               pytest suite (mock providers/pages/feeds, no live network)
data/                local DB, documents, screenshots, browser profiles (gitignored)
docs/                architecture, discovery/outreach, AI providers, security,
                     Windows setup, roadmap
```

## Documentation

- [Architecture & data flow](docs/ARCHITECTURE.md)
- [Resume discovery, startup radar & outreach](docs/DISCOVERY_AND_OUTREACH.md)
- [Autonomy settings](docs/AUTONOMY.md)
- [Configuring AI providers](docs/AI_PROVIDERS.md)
- [Security & privacy model](docs/SECURITY.md)
- [Windows installation](docs/WINDOWS_SETUP.md)
- [Roadmap and phase status](docs/ROADMAP.md)

## Database migrations

The app auto-creates a fresh SQLite schema on startup for convenience. For versioned
schema management, Alembic is configured:

```powershell
.\.venv\Scripts\alembic.exe upgrade head     # fresh database
.\.venv\Scripts\alembic.exe stamp head       # once, for a DB previously auto-created
```

PostgreSQL is supported by SQLAlchemy; point `AUTOAPPLY_DATABASE_URL` at it and install a
compatible driver.

## Known limitations

- Application assistance is best-effort on standard HTML forms; complex ATS widgets or
  pages behind login/CAPTCHA require manual completion by design.
- LinkedIn and similar sites are not scraped; they open as user-driven searches.
- Funding signals are headline heuristics and may be incomplete; ATS auto-discovery covers
  Greenhouse, Lever and Ashby public boards only.
- Email reply tracking, inbox integration and automatic follow-ups are not implemented.
- SMTP uses app-password authentication rather than OAuth; you are responsible for outreach
  compliance (GDPR/anti-spam) and honouring opt-outs.
- Single local user; the API binds to `127.0.0.1` by default and has no multi-user auth.
- Model quality varies; deterministic fallbacks keep the workflow usable but less tailored.


