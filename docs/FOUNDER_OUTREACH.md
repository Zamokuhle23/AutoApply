# Founder Outreach — Phase 1

This module is deliberately separate from the existing job-linked Outreach module.

## What Phase 1 adds

- CSV and XLSX spreadsheet import.
- Automatic and manual column mapping.
- Startup/contact validation and campaign-level deduplication.
- Separate contact classifications:
  - `founder`
  - `company_inbox`
  - `team_member`
  - `unknown`
- Founder names are stored as a list while one contact is kept per unique startup/email pair.
- Original uploaded file, spreadsheet row number and raw row values are preserved.
- Funding dates are parsed separately from batch labels. A batch label such as
  `2025 Spring batch` never produces an invented exact date.
- Campaign defaults: automatic sending off, daily limit 10, 3–5 minute interval,
  campaign approval required.

## Import APIs

- `POST /api/founder-outreach/imports/preview`
- `POST /api/founder-outreach/imports`
- `GET /api/founder-outreach/imports`
- `GET/POST /api/founder-outreach/campaigns`
- `GET/PATCH /api/founder-outreach/campaigns/{id}`
- `GET /api/founder-outreach/startups`
- `GET /api/founder-outreach/startups/{id}`
- `GET/PATCH /api/founder-outreach/contacts`
- `GET /api/founder-outreach/overview`

Upload one file as multipart form data. The optional `mapping` form value is a JSON
object keyed by import field, for example:

```json
{
  "startup_name": "Company",
  "website": "Website",
  "funding_date": "Funding date",
  "founder_name": "Contact / founders",
  "founder_email": "Email"
}
```

Without `mapping`, headers are mapped automatically. The CarrerLift sheet maps as:

| Sheet column | Import field |
|---|---|
| Company | startup_name |
| Website | website |
| Funding date | funding_date |
| Contact / founders | founder_name |
| Email | founder_email |
| Amount reported | funding_amount |
| Funding round | funding_round |
| Location | country |
| What they do | industry |
| Stage | stage/notes |
| Email type | contact classification |
| Email source | audit metadata only |
| Source file | audit metadata only |

**Email source is never used as the startup website.**

## Funding date statuses

- `parsed` — a full calendar date with an exact day.
- `batch_label` — e.g. `2025 Spring batch`; no exact date inferred.
- `partial` — only a month/year or year.
- `ambiguous` — cannot be safely parsed.
- `missing` — empty.

Ambiguous, partial and batch entries set `funding_date_ambiguous=True` for review.

## Database

New tables are created by the application (`Base.metadata.create_all`) and by Alembic
revision `b4f5056080c9`. To upgrade a fresh migrated database:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Phase 2 research

Research is implemented in `app/services/founder_outreach/`:

- `website_discovery.py` — discovers and fetches official-domain pages.
- `research.py` — evidence validation, AI extraction, fallback, review and approval.
- `schemas.py` — structured research and manual-edit schemas.

### APIs

- `POST /api/founder-outreach/startups/{id}/research`
- `POST /api/founder-outreach/research/batch`
- `GET /api/founder-outreach/research`
- `GET /api/founder-outreach/startups/{id}/research`
- `GET /api/founder-outreach/research/{id}`
- `GET /api/founder-outreach/research/{id}/evidence`
- `PATCH /api/founder-outreach/research/{id}`
- `POST /api/founder-outreach/research/{id}/approve`
- `POST /api/founder-outreach/research/{id}/retry`

### Extraction rules

- Every material finding stores an evidence id, source URL, page title, exact quote,
  retrieval timestamp and content hash.
- Facts use `verified`, `inferred` or `unknown`. A verified fact is downgraded if its
  quote cannot be found on the supplied page.
- Website text is wrapped as untrusted data for AI prompts. Injection markers are stored
  on the research record and set it to `needs_review`.
- Common optional paths returning HTTP 404 are skipped without degrading research.
  Network, 5xx and blocked page failures are reported; partial profiles remain usable.
- Re-running research compares page fingerprints. Unchanged pages reuse the existing
  profile without another AI call. A changed page resets review to draft.
- Provider failure produces a conservative homepage-evidence fallback marked `partial`.

### Research statuses

- `pending`
- `running`
- `completed`
- `partial`
- `blocked`
- `failed`

Review statuses: `draft`, `needs_review`, `approved`.

## Phase 3 opportunity matching

The matching engine uses only approved research profiles. It produces up to three
startup-specific opportunities, ranked with a primary recommendation and alternatives.

### APIs

- `GET/PUT /api/founder-outreach/settings/opportunity-profile`
- `POST /api/founder-outreach/startups/{id}/opportunities`
- `POST /api/founder-outreach/startups/{id}/opportunities/regenerate`
- `POST /api/founder-outreach/opportunities/generate`
- `GET /api/founder-outreach/opportunities`
- `GET /api/founder-outreach/startups/{id}/opportunities`
- `GET /api/founder-outreach/opportunities/{id}`
- `GET /api/founder-outreach/opportunities/{id}/evidence`
- `PATCH /api/founder-outreach/opportunities/{id}`
- `POST /api/founder-outreach/opportunities/{id}/approve`
- `POST /api/founder-outreach/opportunities/{id}/reject`

### Scoring

Scores are 0–100 across business relevance, evidence strength, technical feasibility,
capability alignment, potential impact and specificity. The overall score is a fixed
weighted blend. Hard gates cap the overall score when evidence is weak, business
relevance is unestablished, capacity alignment is poor, or the idea is generic. High
technical feasibility cannot compensate for missing evidence or relevance.

Review states: `draft`, `needs_review`, `approved`, `rejected`.
Startup statuses include `completed`, `needs_review`, `no_strong_match` and `failed`.
Opportunities are never approved automatically.

The dedicated review UI is available at `/founder-opportunities`.

## Phase 4 founder email drafts

Email generation is strictly draft-only. No sending or automatic approval is implemented.

Prerequisites enforced in code:

- approved completed/partial research
- an approved primary opportunity
- an eligible verified founder contact
- no active suppression record
- no existing campaign email unless regeneration is explicit

The AI writes a unique subject and 100–160 word body from the approved research,
approved opportunity, selected capability profile and cited evidence. The service then
runs deterministic checks (identity, evidence, word count, call to action, metrics,
generic openings, product-use implications, similarity) plus an AI quality review.
Hard deterministic failures cannot be overridden by AI scores. Up to three generation
attempts are recorded with quality results.

Quality threshold defaults to 80. Emails below threshold or with hard failures are
`needs_review`. Campaign-wide similarity checks compare body and opening similarity.
Manual approval revalidates eligibility and quality.

### APIs

- `POST /api/founder-outreach/emails/generate`
- `POST /api/founder-outreach/emails/generate/batch`
- `POST /api/founder-outreach/campaigns/{id}/emails/generate`
- `GET /api/founder-outreach/emails`
- `GET/PATCH /api/founder-outreach/emails/{id}`
- `GET /api/founder-outreach/emails/{id}/quality`
- `GET /api/founder-outreach/emails/{id}/preview`
- `POST /api/founder-outreach/emails/{id}/regenerate`
- `POST /api/founder-outreach/emails/{id}/approve`
- `POST /api/founder-outreach/emails/{id}/reject`
- `POST /api/founder-outreach/emails/bulk-approve`

The dedicated review UI is `/founder-emails`. Sending, suppression enforcement at send
time, scheduling, bounce/reply handling and campaign execution remain Phase 5.
