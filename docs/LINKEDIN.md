# LinkedIn assist (manual search, user-authorized capture)

LinkedIn's terms prohibit automated search-result scraping and unauthorized automation. AutoApply
therefore does **not** scrape LinkedIn search results, auto-click jobs, or auto-apply through
LinkedIn. Instead it provides an assisted flow around pages you explicitly open.

## Flow

1. **Discovery → LinkedIn assist → Open LinkedIn search.**
   This opens a visible Chromium window with a persistent LinkedIn profile and a remote-filtered
   search URL (`f_WT=2`, location Worldwide) built from your target titles.
2. **Sign in manually.** AutoApply never receives your LinkedIn password; the session stays in
   the Playwright browser profile.
3. Search/filter and open a specific job yourself. AutoApply does not read result pages.
4. Click **Capture current job**. The app reads only that job page and shows a preview.
5. The capture is accepted only when the job explicitly says **worldwide / global / anywhere**
   remote. Country- or region-restricted roles are blocked.
6. Review the title, company, location, description, external apply URL and Easy Apply warning,
   then click **Import worldwide job**.

## What is extracted

- Job title, company, location, description.
- LinkedIn job ID and URL.
- An external apply URL if one is visible on the page.
- Easy Apply presence (warning only; no LinkedIn application is submitted).
- Global-remote evidence or the reason it was rejected.

## What is not done

- No scraping of LinkedIn search-result lists.
- No automated clicking through jobs, Easy Apply, messages, or applications.
- No bypass of login, CAPTCHA, MFA, rate limits, or anti-bot controls.
- No automated LinkedIn submission; final applications remain in the controlled browser flow.

## Verification of worldwide remote

A job is importable only if the page states worldwide/global/anywhere remote and is not
country- or region-restricted. Absence of a restriction is **not** treated as worldwide.

## Practical notes

- You log in yourself; the persistent profile is under `data/browser_profiles/linkedin`.
- If the page layout changes and capture fails, paste the posting into Manual job or Bulk URL
  import instead.
- Use the external apply URL where available; Easy Apply must be handled manually.
