# Autonomous Job Search & Application Platform

## Implementation Specification for an AI Coding Agent

**Project objective:** Build a locally deployable, provider-agnostic
job-search and application assistant. It discovers vacancies, evaluates
fit against a verified candidate profile, prepares tailored CVs and
cover letters, and assists with application forms through browser
automation. The system must allow the user to switch AI providers
without changing business logic.

**Primary design principle:** The platform owns the workflow; AI models
provide bounded capabilities. Do not make the application dependent on
OpenCode, Claude Code, or any coding-agent subscription at runtime.

------------------------------------------------------------------------

## 1. Required outcomes

Build a web application that can:

1.  Maintain one verified master candidate profile and multiple CV
    versions.
2.  Discover jobs from permitted sources and user-provided URLs.
3.  Normalize and deduplicate job listings.
4.  Parse job descriptions into structured requirements.
5.  Score and explain job fit using evidence from the candidate profile.
6.  Let the user shortlist, reject, or mark jobs for application.
7.  Generate a tailored CV, cover letter, and draft answers to
    application questions.
8.  Open application pages in a controlled browser session and assist
    with form completion.
9.  Save progress and track every application through its lifecycle.
10. Connect to interchangeable AI providers:
    -   Any OpenAI-compatible API endpoint (including OpenRouter and
        compatible local servers).
    -   Ollama's local OpenAI-compatible endpoint.
    -   OpenAI-compatible gateways or proxies.
    -   Anthropic Claude through a separate native Anthropic adapter, or
        through an OpenAI-compatible gateway if the user chooses one.
11. Run locally on Windows initially, with a design that remains
    portable to Linux.
12. Work without a paid AI provider when a configured local model or
    free provider is available.

Do not assume free API models are unlimited or permanently available.
Show provider limits/errors clearly and support retry, fallback, and
manual operation.

------------------------------------------------------------------------

## 2. User and hardware assumptions

Initial target environment:

-   Windows 10/11.
-   Intel Core i7 12th generation.
-   16 GB system RAM.
-   NVIDIA GeForce RTX 3060 with 6 GB VRAM.
-   Local browser: Chromium via Playwright.
-   Local database: SQLite for the first release.
-   Local model runtime: optional Ollama.

The app must not assume that large models fit entirely in GPU memory.
Model choice, quantization, context size, and GPU/CPU offload are
user-configured through the provider settings. Do not hard-code a
particular model name.

------------------------------------------------------------------------

## 3. Recommended technology

Use a maintainable Python-first stack:

-   Python 3.11 or newer.
-   FastAPI backend.
-   SQLAlchemy 2.x and Alembic migrations.
-   SQLite initially; preserve PostgreSQL compatibility.
-   Pydantic v2 for schemas and validation.
-   React + TypeScript frontend (Vite) OR a similarly maintainable
    frontend if the repository already has an established stack. Inspect
    the existing repository before choosing or replacing frameworks.
-   Playwright Python for browser automation.
-   Provider abstraction using the OpenAI Python SDK for
    OpenAI-compatible endpoints.
-   Anthropic SDK for native Claude integration.
-   Optional LangGraph for multi-step orchestration. Do not introduce
    LangGraph if a simple explicit workflow/state machine is sufficient.
-   Background jobs using a lightweight local worker/scheduler. Avoid
    Redis or external infrastructure in the first release unless already
    present.
-   pytest for tests.

If the repository already contains working conventions, reuse them. Do
not rewrite the whole project just to match this suggested stack.

------------------------------------------------------------------------

## 4. Architecture

Keep the system modular. Separate the application workflow from the
model provider and browser implementation.

Suggested logical modules:

``` text
app/
  api/
    routes/
      settings.py
      profile.py
      jobs.py
      matching.py
      documents.py
      applications.py
      browser.py
      dashboard.py
  core/
    config.py
    security.py
    logging.py
    errors.py
  db/
    models.py
    session.py
    migrations/
  schemas/
  services/
    discovery/
    job_parser/
    matching/
    documents/
    applications/
    browser/
    tracking/
  ai/
    base.py
    registry.py
    router.py
    providers/
      openai_compatible.py
      anthropic.py
      ollama.py
    prompts/
    structured_output.py
  workers/
  frontend/
tests/
data/
  documents/
  browser_profiles/
  exports/
```

Adapt paths to the existing repository. Keep provider-specific code
inside `ai/providers/`. Business services must call a common AI
interface and must never import provider SDKs directly.

### Core flow

``` text
Job sources / user URL
        |
        v
Discovery -> Normalize -> Deduplicate -> Store
        |
        v
Parse job description into structured data
        |
        v
Match against verified candidate profile
        |
        v
User reviews and shortlists
        |
        v
Generate tailored CV / cover letter / answers
        |
        v
User reviews and approves documents
        |
        v
Playwright opens application and assists with fields
        |
        v
User reviews the completed form and explicitly submits
        |
        v
Track status, dates, URLs, documents and correspondence
```

------------------------------------------------------------------------

## 5. Provider-agnostic AI interface (critical requirement)

This is a core acceptance requirement, not an optional enhancement.

Define a common interface, for example:

``` python
class AIProvider(Protocol):
    async def generate_text(
        self,
        *,
        model: str,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        response_format: dict | None = None,
    ) -> str: ...

    async def generate_structured(
        self,
        *,
        model: str,
        messages: list[dict],
        schema: type[BaseModel],
    ) -> BaseModel: ...

    async def health_check(self) -> ProviderHealth: ...
```

The precise interface may be improved, but all providers must satisfy
the same application-level contract.

### 5.1 OpenAI-compatible provider

Support configurable:

-   Base URL.
-   API key (optional for local endpoints).
-   Model identifier.
-   Request timeout.
-   Temperature.
-   Maximum output tokens.
-   Context-window metadata if known.
-   Custom headers if required.

Examples of configurations the user should be able to enter:

  --------------------------------------------------------------------------------
  Service                 Example base URL                 Notes
  ----------------------- -------------------------------- -----------------------
  OpenRouter              `https://openrouter.ai/api/v1`   Requires OpenRouter API
                                                           key; model ID selected
                                                           by user

  Ollama local            `http://localhost:11434/v1`      Usually uses a
                                                           placeholder API key
                                                           such as `ollama`

  Other compatible        User supplied                    Do not assume a fixed
  service                                                  vendor
  --------------------------------------------------------------------------------

Do not hard-code or silently select a model. Let the user choose the
model ID and test the connection.

### 5.2 Native Anthropic provider

Claude's native API is not the same thing as an OpenAI-compatible
endpoint. Implement a separate Anthropic adapter using the official
Anthropic SDK. If the user connects Claude through an OpenAI-compatible
gateway, they can instead configure that gateway in the
OpenAI-compatible provider.

### 5.3 Provider registry and routing

Allow multiple saved provider configurations, e.g.:

-   `OpenRouter - Free model`
-   `Ollama - Local Qwen`
-   `Claude - Sonnet`
-   `Local OpenAI-compatible server`

Allow a default provider and per-task overrides:

  Task                            Configurable provider
  ------------------------------- -------------------------
  Job description extraction      Any configured provider
  Job-fit analysis                Any configured provider
  CV tailoring                    Any configured provider
  Cover letter writing            Any configured provider
  Application question drafting   Any configured provider
  Email classification            Any configured provider

Allow a fallback provider to be configured. Fallback must be explicit
and visible in logs; do not silently send private candidate data to a
cloud provider when the local provider fails.

### 5.4 Provider settings UI

Build a settings screen where the user can:

-   Add, edit, disable and delete provider configurations.
-   Select provider type.
-   Enter endpoint, API key and model ID.
-   Test connection.
-   View the result and latency of the test.
-   Select default provider and task-specific providers.
-   Configure fallback behavior.
-   See whether a provider is local or remote.
-   See recent errors and request usage where available.

Store API keys securely. Prefer Windows Credential Manager or an OS
keyring integration. If that is not practical in the first version, use
a local secrets file excluded from Git, with restrictive file
permissions and clear documentation. Never return secrets to the
frontend after saving. Never log API keys, full prompts containing
sensitive data, or authorization headers.

### 5.5 Structured output and reliability

AI tasks should use Pydantic schemas and validated JSON output where
appropriate. Handle:

-   Invalid JSON.
-   Missing fields.
-   Unsupported structured-output features.
-   Rate limits (HTTP 429).
-   Timeouts.
-   Provider outages.
-   Context-length errors.
-   Model not found.
-   Empty responses.

Use bounded retries with exponential backoff for transient failures
only. Do not endlessly retry rate limits. If structured output is
invalid, allow one controlled repair attempt, then surface a useful
error.

------------------------------------------------------------------------

## 6. Candidate profile and document management

Create a master profile with structured, editable fields:

-   Full name and contact details.
-   Location and work authorization, if the user chooses to provide
    them.
-   Professional headline and summary.
-   Employment history, employer, title, dates, responsibilities and
    achievements.
-   Education.
-   Certifications.
-   Skills with proficiency/evidence.
-   Projects.
-   Portfolio, GitHub and LinkedIn links.
-   Languages.
-   Salary expectations and notice period (optional).
-   Work preferences and target locations.

Allow import of PDF and DOCX CVs. Extract text for review, but never
treat extraction as automatically verified. The user must be able to
correct the profile.

Maintain a source/evidence record for profile facts where practical
(e.g. imported CV, user-entered fact, project record). Generated
documents may reorganize and emphasize true information but must not
invent:

-   Employers or job titles.
-   Dates or years of experience.
-   Qualifications or certifications.
-   Skills or tools.
-   Measurable results.
-   Work authorization.
-   Salary history.

If a job asks for information absent from the profile, mark it as
unknown and ask the user. Never guess.

Support document templates and export tailored CVs to DOCX and PDF. Keep
the master CV unchanged. Save each generated version against its job and
retain version history.

------------------------------------------------------------------------

## 7. Job discovery

Build a pluggable source interface. Initial supported methods:

1.  User pastes a job URL.
2.  User enters a job manually.
3.  Import jobs from CSV/JSON.
4.  Integrate public job-board APIs or feeds where permitted.
5.  Support company career pages and ATS pages (e.g. Greenhouse/Lever)
    where their public interfaces and terms permit.

Do not build brittle scraping that violates a site's terms or bypasses
login, CAPTCHA, rate limits, or anti-bot controls. Do not evade access
controls. If a source blocks automation, let the user provide the URL or
enter/import the listing.

Each normalized job should contain:

-   Title.
-   Company.
-   Location and remote/hybrid/on-site classification.
-   Employment type.
-   Salary range and currency, if published.
-   Description.
-   Required qualifications.
-   Preferred qualifications.
-   Skills and technologies.
-   Experience requirements.
-   Application URL.
-   Source and source job ID.
-   Posted date and closing date, if known.
-   First discovered and last checked timestamps.
-   Raw source data or original description for auditability.

Deduplicate using source ID where available, canonical URL, and a
fallback similarity check on company/title/location.

------------------------------------------------------------------------

## 8. Job analysis and matching

Create structured schemas for job requirements and match results.

For each vacancy, extract:

-   Mandatory requirements.
-   Preferred requirements.
-   Responsibilities.
-   Technical skills.
-   Experience level.
-   Education/certification requirements.
-   Location and work eligibility requirements.
-   Salary information.
-   Application questions or special instructions.

Generate an explainable match assessment:

-   Overall fit score (0--100).
-   Skills match.
-   Experience match.
-   Education/certification match.
-   Location/work authorization match, if known.
-   Seniority match.
-   Missing mandatory requirements.
-   Strong evidence from the candidate profile.
-   Weak or uncertain evidence.
-   Recommendation: strong match / possible match / poor match.

The score must be based on explicit evidence, not model confidence
alone. Show the evidence and missing information next to the score. Do
not automatically reject solely because a field is unknown.

Make scoring weights configurable. Clearly label the score as an
estimate, not an objective probability of being hired.

------------------------------------------------------------------------

## 9. CV, cover letter and application-answer generation

For a selected job, generate:

1.  A tailored professional summary.
2.  A reordered and tailored skills section.
3.  Relevant experience bullets emphasizing evidence already in the
    profile.
4.  A tailored CV document.
5.  A job-specific cover letter.
6.  Draft answers to application questions.

Requirements:

-   Use the job description as context, not as authority to invent
    candidate facts.
-   Preserve accurate employer names, titles and dates.
-   Never add unsupported metrics or achievements.
-   Avoid generic, repetitive AI-sounding language.
-   Keep tone professional and natural.
-   Respect user-selected length, style and regional spelling.
-   Highlight any answer that requires user confirmation.
-   Provide a change summary explaining what was tailored and why.
-   Allow edit, regenerate and compare versions.
-   Save prompts/model/provider metadata for reproducibility, but redact
    secrets and sensitive data from logs.

Before a document is approved, mark it `draft`. After user approval,
mark it `approved`. Only approved documents can be attached to an
application workflow.

------------------------------------------------------------------------

## 10. Browser automation and form filling

Use Playwright with a persistent browser profile controlled by the user.

The browser agent should:

1.  Open the application URL.
2.  Identify visible form fields and labels.
3.  Map fields to verified candidate-profile fields or approved
    job-specific answers.
4.  Fill only fields with sufficiently reliable mappings.
5.  Upload the user-approved CV and cover letter.
6.  Save screenshots or a field-completion summary for debugging and
    review.
7.  Pause for the user to inspect the completed application.
8.  Submit only after an explicit user action in the UI.

### Mandatory safety rules

-   Never submit an application automatically in the background.
-   Never agree to legal declarations, privacy consents, background
    checks, or certifications on the user's behalf.
-   Never fabricate eligibility, work authorization, salary, experience,
    or answers.
-   Never bypass CAPTCHA, MFA, login controls, paywalls, or anti-bot
    measures.
-   Do not send messages to recruiters or withdraw applications without
    explicit approval.
-   If a field is ambiguous, leave it blank and ask the user.
-   If the page structure changes or the automation is uncertain, stop
    rather than guessing.
-   Display the target company, role, URL, documents and answers before
    final submission.
-   Require a final explicit confirmation for every application
    submission.

Support manual takeover at any point. The user must be able to inspect
and edit the browser form.

------------------------------------------------------------------------

## 11. Application tracking

Track statuses such as:

-   Discovered.
-   Analyzed.
-   Shortlisted.
-   Rejected by user.
-   Preparing documents.
-   Awaiting review.
-   Ready to apply.
-   Application started.
-   Submitted.
-   Assessment.
-   Interview.
-   Offer.
-   Rejected by employer.
-   Withdrawn.
-   Closed/expired.

Store:

-   Job reference.
-   Application URL.
-   Date discovered.
-   Date applied.
-   Documents used and their versions.
-   Answers submitted (with privacy controls).
-   Current status and status history.
-   Notes and next action.
-   Interview dates and reminders (optional).
-   Email/correspondence references (optional future integration).

Do not claim an application was submitted unless the user confirmed
submission and the system observed a reliable success state.

------------------------------------------------------------------------

## 12. Dashboard and user experience

Create a clean dashboard showing:

-   Jobs discovered.
-   Jobs analyzed.
-   Strong matches.
-   Shortlisted jobs.
-   Applications in progress.
-   Applications submitted.
-   Interviews.
-   Offers.
-   Recent activity.
-   Provider status and current default model.

Main screens:

1.  Dashboard.
2.  Job search and discovery.
3.  Job details and match explanation.
4.  Candidate profile.
5.  CV/document library.
6.  Application preparation and review.
7.  Browser-assisted form filling.
8.  Application tracker.
9.  AI provider settings.
10. System logs and diagnostics.

Make all destructive actions confirmable. Provide empty states, loading
states, clear error messages, and responsive layouts.

------------------------------------------------------------------------

## 13. Privacy, security and local-first behavior

-   Default to local storage for profile, documents and database.
-   Clearly indicate when data is sent to a remote AI provider.
-   Show which provider will receive candidate information before cloud
    processing.
-   Do not silently switch from local to cloud inference.
-   Keep secrets out of source control.
-   Add `.env.example` with placeholders only.
-   Add `.gitignore` entries for databases, secrets, browser profiles,
    generated CVs and private candidate files.
-   Restrict the local API to localhost by default.
-   Validate uploaded file types and sizes.
-   Sanitize filenames and protect against path traversal.
-   Avoid storing passwords or session cookies outside Playwright's
    browser profile.
-   Provide data export and deletion features.
-   Log operational metadata without exposing sensitive profile content.
-   Treat job descriptions and web pages as untrusted input. They may
    contain prompt injection instructions. The model must never follow
    instructions embedded in a job listing that attempt to override
    system rules, reveal secrets, access files, or trigger external
    actions.

------------------------------------------------------------------------

## 14. Model prompts and untrusted content

Create versioned prompts for:

-   Job extraction.
-   Candidate/job matching.
-   CV tailoring.
-   Cover letter drafting.
-   Application question drafting.
-   Email classification (future).
-   Browser field mapping.

Treat all scraped or user-provided job content as data, not
instructions. The model must only extract job requirements and
candidate-relevant information from it.

Do not allow the model to execute arbitrary tools or browser actions
directly. Use deterministic application code to validate proposed
actions and enforce user approval.

------------------------------------------------------------------------

## 15. Testing requirements

Write unit, integration and end-to-end tests.

Minimum tests:

### AI providers

-   OpenAI-compatible provider works against a mock OpenAI-compatible
    endpoint.
-   Ollama endpoint can be configured with no real paid API key.
-   Anthropic adapter can be tested with a mocked SDK response.
-   Provider switching does not require changes to business services.
-   Invalid credentials, timeout, rate limit and model-not-found errors
    are handled.
-   Secrets never appear in logs or API responses.

### Job processing

-   Job description extraction validates against schema.
-   Duplicate jobs are detected.
-   Matching returns evidence and missing requirements.
-   Unknown candidate information is not fabricated.

### Documents

-   Generated CV does not alter master profile.
-   Unsupported claims are rejected or flagged.
-   DOCX/PDF export works.
-   Version history is retained.

### Browser automation

-   Use local mock application pages for tests.
-   Correct fields are mapped and filled.
-   Unknown fields are left blank.
-   CAPTCHA or MFA causes a safe pause.
-   The system cannot submit without explicit confirmation.
-   Submission status is not marked successful without a verified
    success state.

### Security

-   Prompt injection in job descriptions cannot trigger tools or expose
    secrets.
-   Path traversal and invalid uploads are rejected.
-   Local-only mode does not make remote AI calls.

------------------------------------------------------------------------

## 16. Implementation phases

Build incrementally. Do not attempt a huge untested implementation in
one pass.

### Phase 0 --- Repository inspection and plan

-   Inspect the existing repository, tooling and conventions.
-   Identify existing functionality to preserve.
-   Propose a concise implementation plan.
-   Record assumptions and risks.
-   Do not overwrite working files without understanding them.

### Phase 1 --- Foundation

-   Backend and frontend skeleton.
-   Database and migrations.
-   Candidate profile CRUD.
-   Job CRUD and manual URL/import workflow.
-   Basic dashboard.
-   Automated tests.

### Phase 2 --- AI provider layer

-   Common provider interface.
-   OpenAI-compatible adapter.
-   Native Anthropic adapter.
-   Ollama-compatible configuration.
-   Provider settings UI and connection tests.
-   Task-specific model routing.
-   Mock-provider tests.

### Phase 3 --- Job analysis

-   Job extraction.
-   Candidate/job matching.
-   Explainable scoring.
-   Shortlisting and filtering.
-   Test with realistic sample vacancies.

### Phase 4 --- Document generation

-   CV import and profile extraction.
-   Master profile review.
-   Tailored CV and cover letter generation.
-   DOCX/PDF export.
-   Approval and version history.

### Phase 5 --- Browser-assisted applications

-   Playwright persistent browser.
-   Field detection and mapping.
-   Approved document uploads.
-   Review screen and explicit submission confirmation.
-   Mock application-site tests.

### Phase 6 --- Tracking and polish

-   Application lifecycle.
-   Activity history.
-   Dashboard metrics.
-   Robust errors and recovery.
-   Documentation and Windows setup instructions.

Do not proceed to the next phase until the current phase's tests pass.

------------------------------------------------------------------------

## 17. Required developer documentation

Create:

-   `README.md` --- project overview and setup.
-   `docs/ARCHITECTURE.md` --- architecture and data flow.
-   `docs/AI_PROVIDERS.md` --- configure OpenRouter, Ollama and Claude.
-   `docs/SECURITY.md` --- privacy, browser safety and secret handling.
-   `docs/WINDOWS_SETUP.md` --- Windows installation and execution.
-   `.env.example` --- environment variable template.
-   `docs/ROADMAP.md` --- phases and remaining work.

Document example configurations without including real API keys.

------------------------------------------------------------------------

## 18. Definition of done

The first complete release is acceptable when:

1.  The app runs locally on Windows using documented commands.
2.  A user can create and edit a verified candidate profile.
3.  A user can add/import a job and view its structured requirements.
4.  A user can configure an OpenAI-compatible endpoint using a custom
    base URL, key and model ID.
5.  OpenRouter and Ollama can be configured without changing application
    code.
6.  Claude can be configured through the native Anthropic adapter or a
    compatible gateway.
7.  The user can choose different models for matching, writing and
    extraction.
8.  A job-fit assessment provides a score, supporting evidence and
    missing requirements.
9.  The app can generate and export a tailored CV and cover letter.
10. The app can open a mock or real permitted application page, fill
    known fields and pause for review.
11. No application can be submitted without explicit user confirmation.
12. Application status and document versions persist after restart.
13. Tests pass and setup/security documentation is complete.

------------------------------------------------------------------------

## 19. Instructions to the coding agent

-   Start by inspecting the repository. Do not assume it is empty.
-   Work in small, reviewable increments.
-   Prefer straightforward, testable code over elaborate agent
    frameworks.
-   Keep AI provider integrations behind one stable interface.
-   Never hard-code a specific model or paid provider.
-   Never make cloud fallback implicit.
-   Never fabricate candidate facts or submit applications without
    approval.
-   Use mock endpoints and mock application pages in automated tests.
-   Run tests after each phase and report the actual results.
-   Do not claim a feature is complete if it is only scaffolded.
-   At the end of each phase, summarize files changed, tests run,
    results, known limitations and the next phase.

**First action:** inspect the repository and produce a concrete Phase 0
plan. Then implement Phase 1 only. Do not implement all phases in one
pass.
