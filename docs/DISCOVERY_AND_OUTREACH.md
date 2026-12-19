# Resume-driven discovery, startup radar and founder outreach

## 1. Resume → search criteria

Discovery is derived from your verified profile:

- **Titles** — target titles, then recent job titles, then headline.
- **Skills/keywords** — your skills plus role-family synonyms (AI/ML, backend, data,
  platform/DevOps).
- **Locations/regions** — target locations plus EMEA/Europe/Global defaults.
- **Remote preference** — from work modes; remote/hybrid searches filter out clearly on-site
  listings.
- **Exclusions** — unpaid, commission-only and internship listings by default.

Create a saved search on **Discovery → Create a search from your resume**. Every run:

1. queries the enabled sources;
2. filters locally against the criteria (so a broad feed is not imported wholesale);
3. deduplicates by URL, source ID and company/title/location similarity;
4. tags jobs from recently funded companies;
5. extracts requirements deterministically;
6. scores fit against the verified profile.

Re-running is safe; duplicates are counted and skipped.

## 2. Sources: what is automated and what is not

Automated through public APIs/feeds (respecting their published interfaces):

| Source | Interface | Notes |
| --- | --- | --- |
| Remotive | Public job API | Remote-first roles |
| Remote OK | Public job API | Remote roles |
| Arbeitnow | Public job API | EU-heavy listings |
| We Work Remotely | Public RSS | Remote programming jobs |
| Himalayas | Public job API | Global remote roles, including worldwide filter |
| Jobicy | Public job API | Remote roles with geographic metadata |
| Startup watchlist | Greenhouse / Lever / Ashby / Workable / Recruitee public boards | Only companies you watch |
| Company career pages | Public HTML + JSON-LD JobPosting | Watchlist domains, robots.txt respected |

Link-only search builders (no scraping, no login trickery):

- LinkedIn Jobs with the remote filter
- Wellfound (startup roles)
- Indeed remote search
- Welcome to the Jungle (EU/EMEA)
- Google Jobs query

**Why no LinkedIn scraper?** LinkedIn's terms prohibit automated scraping and the site
requires authentication. AutoApply deliberately opens a user-driven search instead. Copy
promising URLs into **Bulk URL import** (up to 25 at a time) or use the existing job-URL
import. This also keeps your account safe.

No source adapter bypasses CAPTCHA, login, paywalls or rate limits. If a source blocks
requests, the run reports the error and continues with other sources.

## 3. Scheduling, pacing and source health

- Each saved search can run automatically (default interval 6 hours; configurable 1–168 h)
  with 0–120 minutes of random jitter. Manual **Run now** always works.
- The worker polls every minute for due searches, stores `last_run_at`, `last_success_at`,
  `next_run_at`, consecutive failures and per-source health.
- Requests are paced per domain (`AUTOAPPLY_DISCOVERY_MIN_INTERVAL`, default 1 s) with jitter;
  each domain has a per-run request budget (`AUTOAPPLY_DISCOVERY_MAX_REQUESTS_PER_DOMAIN`,
  default 30). Adapters run sequentially (concurrency cap 1).
- 429/503 responses record `Retry-After`, and failed sources receive exponential backoff
  (6 h doubling, capped at 24 h). A source that is blocked is skipped until its backoff ends.
- If every source fails, the search backs off; if some succeed, only failed sources back off.
- Disable a source in **Discovery → Sources & compliance**; a reason is stored and scheduled
  runs skip it. LinkedIn is documented as manual-only; random delays are not treated as
  permission to automate it.
- **Google Jobs** can be enabled with a SerpAPI key (Discovery → Google Jobs). It is an
  external search API, not Google page scraping. Indeed and LinkedIn remain user-driven links.

## 4. External apply URLs, routes and global eligibility

For every discovered job the platform records:

- original listing URL and canonical listing URL;
- employer/ATS external apply URL only after verification (unverified candidates stay in the raw audit data);
- company careers/board URL where identifiable;
- redirect chain (sensitive query parameters stripped) and resolution timestamp;
- `application_route`: `QUICK_APPLY`, `APPLY_EXTERNALLY` or `UNKNOWN`;
- `application_provider` (Greenhouse, Lever, Ashby, Workday, employer site, job platform…);
- route evidence and resolution status: `resolved`, `unavailable`, `blocked`, `ambiguous`,
  `needs_review`.

Resolution makes one ordinary page fetch (plus safe redirects and at most one verification
fetch of the top apply link). It parses canonical links, JSON-LD JobPosting data and apply
links, prefers known ATS/employer destinations, and flags equally-ranked links as ambiguous.
It never clicks Apply buttons or performs irreversible actions. `Quick Apply` is only set
when source metadata says a native flow exists — never from an "Easy Apply" phrase alone.

Eligibility is extracted separately from the description/location:

- target titles are matched semantically (AI/ML/Python/backend engineering variants);
- `worldwide` only with explicit global language ("work from anywhere", "worldwide");
- bare location country names such as `USA`, `UK` and `Austria` are treated as
  country restrictions, not as worldwide;
- `regional` / `country_specific` roles are imported only when the scope includes
  Eswatini/Swaziland or a broad eligible region (Africa, EMEA, Global, Worldwide);
  US-only, UK-only, EU/Europe-only and other country restrictions are excluded;
- `unknown` for a remote role with no eligibility statement — never assumed worldwide;
- `not_remote`/hybrid/on-site roles are excluded.

The evidence, countries, timezone overlap, sponsorship language and notes are stored and
shown on the job; the filterable CSV column is `global_remote_eligibility`.

## 5. CSV pipeline

After each successful discovery or startup import, and after bulk analysis, AutoApply writes
`data/exports/jobs.csv` atomically (temp file + replace). It contains one row per stable job
identity (so re-runs update instead of appending duplicates), stable columns, UTF-8 encoding
and standards-compliant quoting for commas, quotes and line breaks. Missing values are empty,
not fabricated.

Columns include: `job_id, job_title, title, company, description, location, remote_type,
worldwide_eligibility, eligible_countries, sponsorship_information, global_remote_eligibility,
employment_type, seniority, salary_min, salary_max, salary_currency, posted_at, closing_at,
discovered_at, source_name, source, source_job_url, original_job_url, canonical_job_url,
company_careers_url, external_apply_url, external_application_url, application_route,
application_provider, ats_provider, application_route_evidence, route_resolution_status,
URL_resolution_status, date_posted, date_discovered, eligibility_evidence, relevance_score,
match_score, match_recommendation, mandatory_gaps, job_status, last_checked_at`.

Discovery provides **Download jobs.csv**, **Rebuild CSV** and **Dated snapshot**. The CSV
never contains API keys, cookies, browser sessions or SMTP credentials. The path can be
changed with `AUTOAPPLY_JOBS_CSV_PATH`.

## 6. Startup radar (recently funded)

**Startups → Refresh funding news** scans:

- TechCrunch venture RSS;
- Hacker News funding stories via the public Algolia API.

Titles are parsed heuristically for company, round (pre-seed, seed, Series A–F, bridge,
growth) and amount. This is best-effort: headlines can be ambiguous and coverage is
incomplete. Signals are stored locally with source links.

**Watch + import jobs**:

1. adds the company to the watchlist;
2. tries public ATS boards for slug variants (`greenhouse`, `lever`, `ashby`);
3. imports jobs from the first working board;
4. marks those jobs as startup/funded and scores them against your profile.

If no public board is found, add the ATS slug manually in **Startups → Add a company
manually**. Watched companies can be included in saved searches through the *Startup
watchlist (ATS)* source.

## 7. Founder / HR outreach

Outreach uses **your own mailbox over SMTP**. No third-party sending service is required.

### Configure

In **Outreach → SMTP mailbox**, set host, port, username, From address and an app password
(for Gmail/Outlook, create an app password rather than using your login password). Choose
STARTTLS (usually 587) or SSL (usually 465), save, then **Test connection**. The password is
stored in the OS keyring, never returned to the UI, and excluded from exports.

### Contacts

- Add founders, CEOs, HR, recruiters or hiring managers manually.
- Optionally **scan a job's application page** for public `mailto:`/text email addresses.
  This fetches one page, is user-triggered, and does not crawl or harvest at scale.
- Purchased lists and bulk harvesting are not supported. Only contact people you have a
  legitimate reason to email.

### Drafts

Drafts use the verified profile plus one job and contact. With a routed provider, the
`outreach_email` task writes a short subject/body. Without one, a deterministic grounded
draft is created.

Every draft:

- mentions the specific role and company;
- includes at most one genuine profile evidence point;
- mentions funding only when the job was tagged from the startup radar;
- avoids invented referrals, mutual connections or company facts;
- always includes an opt-out line;
- flags unsupported numeric claims; flags must be cleared by editing before approval.

### Approval and sending

1. Review/edit the subject and body.
2. **Approve** the draft (flags must be resolved).
3. Tick the confirmation box and type **SEND**.
4. AutoApply sends via SMTP once and records the timestamp, message ID and contact.

There is no background sending and no automatic follow-up. A daily limit (default 10,
maximum 50) prevents accidental floods. Sending twice to the same contact about the same job
is blocked. Sent messages cannot be deleted from the audit history.

### Compliance

Email outreach is regulated. You are responsible for:

- a lawful basis for contacting the person (e.g. legitimate interest);
- accurate sender identity and a working reply address;
- honouring opt-outs and deletion requests immediately;
- keeping volumes low and messages relevant;
- local anti-spam and privacy rules (GDPR/UK GDPR/PECR etc. in Europe).

AutoApply keeps drafts and send records locally. It does not track opens, inject pixels, or
send attachments automatically.

## 8. Recommended workflow

1. Verify your profile.
2. Refresh the startup radar and watch/import a few relevant companies.
3. Create a resume-based search (include the startup watchlist if useful) and run it.
4. Review scored jobs; shortlist strong/possible matches.
5. Generate and approve documents.
6. Use browser assistance to fill the form and submit explicitly.
7. For high-interest startups, add a founder/HR contact, generate a grounded email, approve
   and send it manually.

## 9. Limitations

- Funding detection is headline-based and can miss companies or misclassify rounds.
- Route/eligibility extraction is deterministic; ambiguous links and unknown eligibility need review.
- Google Jobs requires an optional paid SerpAPI key; Google/Indeed/LinkedIn pages are not scraped.
- ATS auto-discovery supports Greenhouse, Lever, Ashby, Workable and Recruitee public boards.
- LinkedIn and similar sites remain manual searches by design.
- SMTP is basic (no OAuth); use app passwords and a reputable provider.
- Reply tracking is not automatic; record responses in the application tracker.


## 10. Application facts

Missing application facts are handled through **Profile → Application facts** or the optional
**about me / cover-letter details** upload next to the CV upload (PDF, DOCX, TXT, MD). It is
merged into the current profile instead of replacing it, extracts a fact bank (sponsorship,
salary, notice, relocation, clearance, availability, custom yes/no facts), and stores the raw
notes in the editable **Cover-letter context** field. Cover-letter drafting uses that context,
and browser field mapping uses the extracted facts. Facts and notes are unverified until you
review and verify the profile.

Browser mapping uses these facts for matching form fields and textareas before leaving a field
blank. Answer drafting uses them where the question matches. If a fact is absent, the answer
stays blank and marked for confirmation — it is never invented.

## 11. Autopilot (safe automation)

**Discovery → Autopilot** reduces routine work while preserving approval gates.

When enabled:

- saved searches are scheduled (default every 6 hours, with jitter); the worker runs them
  even when the UI is closed;
- after discovery, jobs are auto-shortlisted when **fit ≥ threshold**, the **title looks like
  a target technical role** (backend/Python/AI/ML/data/software), and **eligibility is
  acceptable**; explicitly restricted country scopes are only accepted when they match your
  location/work-authorization text;
- the top shortlisted jobs without documents get **CV, cover letter and answer drafts**
  prepared automatically (configurable batch size; uses the routed AI provider);
- with **Auto-approve clean drafts** enabled, drafts with zero grounding flags are approved
  and jobs with an approved CV + cover letter become **ready to apply**;
- routes and the CSV are updated automatically.

Autopilot deliberately **does not**:

- submit applications by itself (the separate **Autonomy** page can, only with explicit
  opt-in and strict preflight);
- send emails;
- handle CAPTCHA/MFA;
- accept legal declarations/consent;
- invent answers not present in the profile;
- apply to LinkedIn/Indeed by scraping.

So the irreducible manual work is profile verification, CAPTCHA/MFA, legal consents, final
application submission, email sends, and any application question whose answer is absent from
the profile. Tune minimum fit, excluded title terms, allowed eligibility, draft batch size and
schedule in the Autopilot card. **Run autopilot now** processes existing analyzed jobs
immediately.
