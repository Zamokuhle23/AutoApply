# Autonomy settings

The **Autonomy** page (`/autonomy`) controls how far AutoApply may proceed without you.
All options are persisted in the local database and can be changed at any time.

## Defaults

| Setting | Default | Purpose |
| --- | --- | --- |
| `auto_fill_applications` | **true** | Fill reliable fields in the controlled browser |
| `auto_attach_approved_documents` | **true** | Upload approved CV/cover letter files |
| `auto_submit_applications` | **false** | Submit automatically after the safety preflight |
| `auto_accept_legal_declarations` | **false** | Stored preference only; see legal rule below |
| `stop_on_captcha` | **true** | Pause the batch on CAPTCHA/MFA; if false, skip that application and continue |
| `require_review_for_unknown_fields` | **true** | Pause when optional fields could not be mapped; required unknown fields always block |

External irreversible actions are off by default.

## Auto-submit preflight

When `auto_submit_applications` is on, AutoApply submits only if **all** are true:

1. The job route is **resolved** to an employer/ATS application page (HTTP jobs with an
   unresolved or needs-review route are skipped).
2. The job has an approved CV **and** approved cover letter.
3. At least one genuine application field was filled; newsletter/subscription fields are
   ignored and cannot count as an application.
4. Every required field was filled from the verified profile or an imported application fact.
5. No required field is unknown, empty, or ambiguous.
6. No legal declaration, consent, certification, background-check authorization, or personal
   attestation is required.
7. No CAPTCHA, MFA, login challenge, or authentication prompt is present.
8. The setting allows unknown optional fields (or there are none).
9. After clicking submit, a reliable success state is observed. Otherwise the application is
   **not** marked submitted.

If any condition fails, the browser stays open, the application is left in review, and the run
stops (or skips the application when `stop_on_captcha` is disabled). Nothing is fabricated.

If a CAPTCHA or verification step pauses the session, complete it yourself in the visible
browser and click **Resume after CAPTCHA** on the Autonomy page. The app rechecks the page,
refreshes the fill state, runs the same preflight, and continues (submitting only if
auto-submit is enabled and every gate passes).

### Legal declarations

`auto_accept_legal_declarations` is persisted for completeness, but it does **not** authorize
the app to accept personal or legal attestations. Those must be completed by you. A bot cannot
give valid consent on your behalf, and AutoApply will not falsely represent it.

CAPTCHA/MFA is never solved or bypassed under any setting.

## CAPTCHA queue

With **stop_on_captcha** off, an application that hits CAPTCHA is kept open and added to the
**CAPTCHA queue** on the Autonomy page. The batch continues with the next application. The
queue shows the job, screenshot, filled/skipped field counts, and a **Resume** button.

Solve the CAPTCHA in the open browser, then click Resume. The app rechecks the page, refills
verified fields, runs the same safety preflight, and submits only if auto-submit is enabled
and all gates pass. The queue lives in the running server process; a server restart closes
those browser sessions (screenshots remain).

## Salary answers

If the job publishes a salary range and its currency matches the form field, Autonomy uses the
published range (the minimum for numeric fields, the range for text fields). Otherwise it uses
your verified salary expectation (currently 60,000 USD/year). It does **not** guess a currency
conversion: a EUR field with only a USD expectation pauses and asks for a EUR fact or published
range.

## Remote-only preference

If your profile work modes contain **remote** and not hybrid/on-site, Autonomy skips roles whose
description or application form requires in-person/hybrid attendance. It does not answer such
questions falsely. With **stop_on_captcha** off, CAPTCHA/MFA applications are skipped (closed,
not solved) and the batch continues.

## Fixing a blocked or ambiguous route

Automatic route resolution is conservative. If a job is blocked, ambiguous or unresolved:

1. Open the job and use **Set route manually**.
2. Paste the employer/ATS application URL (for example a Greenhouse, Lever, Ashby, Workable or
   Recruitee job URL).
3. Choose **Apply externally** and click **Save & approve route**.

That user approval marks the route resolved so Autonomy can consider the job. It still cannot
submit unless all other preflight checks pass. For same-host apply pages that point to an ATS,
the resolver also reads the canonical link automatically.

## Dropdowns and file uploads

Native select fields are matched to profile values/facts and selected by option label. Country
is derived from your profile location, and language proficiency from your profile languages.
Generic **Attach** file inputs are mapped by order: first to the approved CV, second to the
approved cover letter (explicit Resume/CV and Cover labels still win).

Custom questions such as notice period, salary, onsite availability, work authorization,
Chinese proficiency, or other yes/no fields must be present in your profile or application
facts. If they are missing, Autonomy pauses rather than inventing them.

## Running

1. Complete and verify your profile and facts.
2. Approve the CV and cover letter for each job you want in the queue.
3. Open **Autonomy**, choose settings, and save.
4. Click **Run autonomy now**, optionally choosing a single job or a batch limit.
5. Watch the visible browser. If the app pauses, finish CAPTCHA/legal declarations and submit
   manually, or close the session and adjust the job documents/facts.

## Audit

Every run writes activity entries: `autonomy_run`, `autonomy_paused`, `autonomy_skipped`,
`application_submitted_automatically`, and settings updates. Screenshots are saved for review.
The run result (submitted/paused/skipped) is stored locally and shown on the page.

## Enforced limits

- No CAPTCHA/MFA/anti-bot bypass.
- No consent, certification or background-check acceptance.
- No submission with unapproved documents.
- No submission of unknown required fields.
- No submission without an observed success state.
- No cloud/provider change; AI routing and local-only policy are unchanged.
