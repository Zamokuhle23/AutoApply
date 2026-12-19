import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Notice,
  PageHeader,
  Spinner,
  formatDate,
  useLoad,
} from "../components/ui";
import type {
  AutomationSettings,
  AutomationStatus,
  DiscoverySource,
  SavedSearch,
  SearchLink,
} from "../types";

export default function Discovery() {
  const criteriaLoad = useLoad(
    () => api.get<{ criteria: Record<string, any>; profile_verified: boolean; notes: string[] }>(
      "/api/discovery/criteria"
    ),
    []
  );
  const sourcesLoad = useLoad(
    () => api.get<{ sources: DiscoverySource[]; note: string }>("/api/discovery/sources"),
    []
  );
  const linksLoad = useLoad(() => api.get<SearchLink[]>("/api/discovery/search-links"), []);
  const searchesLoad = useLoad(() => api.get<SavedSearch[]>("/api/discovery/searches"), []);
  const automationLoad = useLoad(() => api.get<AutomationStatus>("/api/automation"), []);
  const [autoForm, setAutoForm] = useState<AutomationSettings | null>(null);

  const [name, setName] = useState("Remote Python / AI / backend");
  const [selectedSources, setSelectedSources] = useState<string[]>([
    "remotive",
    "remoteok",
    "arbeitnow",
    "weworkremotely",
  ]);
  const [maxResults, setMaxResults] = useState(40);
  const [urls, setUrls] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busySearchId, setBusySearchId] = useState<number | null>(null);
  const [scheduleEnabled, setScheduleEnabled] = useState(true);
  const [intervalHours, setIntervalHours] = useState(6);
  const [jitterMinutes, setJitterMinutes] = useState(10);
  const webSearchLoad = useLoad(
    () =>
      api.get<{
        enabled: boolean;
        gl: string;
        hl: string;
        has_key: boolean;
        note: string;
        usage: {
          month: string;
          used: number;
          limit: number;
          remaining: number;
          resets_on: string;
          exhausted: boolean;
        };
      }>("/api/discovery/web-search"),
    []
  );
  const [webForm, setWebForm] = useState({ enabled: false, api_key: "", gl: "us", hl: "en" });
  const [linkedinSession, setLinkedinSession] = useState<Record<string, any> | null>(null);
  const [linkedinPreview, setLinkedinPreview] = useState<Record<string, any> | null>(null);

  useEffect(() => {
    if (automationLoad.data) {
      setAutoForm(JSON.parse(JSON.stringify(automationLoad.data.settings)));
    }
  }, [automationLoad.data]);

  useEffect(() => {
    if (webSearchLoad.data) {
      setWebForm((current) => ({
        ...current,
        enabled: webSearchLoad.data!.enabled,
        gl: webSearchLoad.data!.gl,
        hl: webSearchLoad.data!.hl,
      }));
    }
  }, [webSearchLoad.data]);

  const criteria = criteriaLoad.data?.criteria;
  const sources = sourcesLoad.data?.sources ?? [];

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
      setBusySearchId(null);
    }
  }

  function patchAuto<K extends keyof AutomationSettings>(key: K, value: AutomationSettings[K]) {
    setAutoForm((current) => (current ? { ...current, [key]: value } : current));
  }

  async function saveAutomation() {
    if (!autoForm) return;
    await run(async () => {
      const result = await api.put<AutomationStatus>("/api/automation", autoForm);
      automationLoad.setData(result);
      setAutoForm(JSON.parse(JSON.stringify(result.settings)));
      searchesLoad.reload();
      setMessage(
        result.settings.enabled
          ? "Autopilot enabled. Discovery schedules, shortlisting and draft preparation are active."
          : "Autopilot disabled."
      );
    });
  }

  async function runAutopilot() {
    if (!autoForm) return;
    await run(async () => {
      const result = await api.post<Record<string, any>>(
        `/api/automation/run?doc_limit=${autoForm.docs_per_batch}`
      );
      automationLoad.reload();
      searchesLoad.reload();
      setMessage(
        result.enabled
          ? `Autopilot: ${result.shortlisted ?? 0} shortlisted, ${result.documents_generated ?? 0} draft document(s) created.` +
            (result.errors?.length ? ` Notes: ${result.errors.join("; ")}` : "")
          : String(result.skipped ?? "Autopilot did not run.")
      );
    });
  }

  async function createSearch() {
    await run(async () => {
      const created = await api.post<SavedSearch & { notes?: string[] }>(
        "/api/discovery/searches/from-profile",
        {
          name,
          sources: selectedSources,
          max_results: maxResults,
          include_startups: true,
          schedule_enabled: scheduleEnabled,
          interval_hours: intervalHours,
          jitter_minutes: jitterMinutes,
        }
      );
      searchesLoad.reload();
      setMessage(
        `Created "${created.name}" from your resume.` +
          (created.notes?.length ? ` ${created.notes.join(" ")}` : "")
      );
    });
  }

  async function openLinkedIn() {
    await run(async () => {
      const result = await api.post<Record<string, any>>("/api/linkedin/sessions", {});
      setLinkedinSession(result);
      setLinkedinPreview(null);
      setMessage(result.message ?? "LinkedIn opened.");
    });
  }

  async function captureLinkedIn() {
    if (!linkedinSession) return;
    await run(async () => {
      const result = await api.post<Record<string, any>>(
        `/api/linkedin/sessions/${linkedinSession.session_id}/capture`
      );
      setLinkedinPreview(result);
      setMessage(
        result.global_ok
          ? "Captured a worldwide/global remote job. Review and import."
          : "Captured, but the job is not explicitly worldwide/global/anywhere remote."
      );
    });
  }

  async function importLinkedIn() {
    if (!linkedinSession) return;
    await run(async () => {
      const result = await api.post<Record<string, any>>(
        `/api/linkedin/sessions/${linkedinSession.session_id}/import`
      );
      setMessage(
        `Imported job #${result.job_id}: ${result.title} at ${result.company}.` +
          (result.external_apply_url ? " External apply link captured." : "")
      );
      setLinkedinPreview(null);
    });
  }

  async function closeLinkedIn() {
    if (!linkedinSession) return;
    await run(async () => {
      await api.post(`/api/linkedin/sessions/${linkedinSession.session_id}/close`);
      setLinkedinSession(null);
      setLinkedinPreview(null);
      setMessage("LinkedIn browser closed.");
    });
  }

  async function patchSearch(search: SavedSearch, payload: Record<string, unknown>) {
    await api.patch<SavedSearch>(`/api/discovery/searches/${search.id}`, payload);
    searchesLoad.reload();
  }

  async function toggleSource(source: DiscoverySource, enabled: boolean) {
    await run(async () => {
      await api.put(`/api/discovery/sources/${source.key}`, {
        enabled,
        disabled_reason: enabled ? "" : source.disabled_reason || "Disabled by user",
      });
      sourcesLoad.reload();
      setMessage(`Source "${source.label}" ${enabled ? "enabled" : "disabled"}.`);
    });
  }

  async function saveWebSearch() {
    await run(async () => {
      const payload: Record<string, unknown> = {
        enabled: webForm.enabled,
        gl: webForm.gl,
        hl: webForm.hl,
      };
      if (webForm.api_key) payload.api_key = webForm.api_key;
      await api.put("/api/discovery/web-search", payload);
      webSearchLoad.reload();
      setWebForm((current) => ({ ...current, api_key: "" }));
      setMessage("Google Jobs / SerpAPI settings saved.");
    });
  }

  async function exportCsv(snapshot: boolean) {
    await run(async () => {
      const result = await api.post<{ rows: number; snapshot?: string | null }>(
        snapshot ? "/api/exports/jobs/snapshot" : "/api/exports/jobs"
      );
      setMessage(
        `CSV updated with ${result.rows} row(s)${
          result.snapshot ? `; snapshot: ${result.snapshot.split("\\").pop()?.split("/").pop()}` : ""
        }.`
      );
    });
  }

  async function resolveRoutes() {
    await run(async () => {
      const result = await api.post<{ attempted: number; resolved: number; errors: string[] }>(
        "/api/discovery/resolve-routes?limit=15"
      );
      searchesLoad.reload();
      setMessage(
        `Resolved ${result.resolved}/${result.attempted} application route(s).` +
          (result.errors.length ? ` Notes: ${result.errors.join("; ")}` : "")
      );
    });
  }

  async function saveCriteria(search: SavedSearch, raw: string) {
    try {
      const criteriaValue = JSON.parse(raw);
      await run(async () => {
        await patchSearch(search, { criteria: criteriaValue });
        setMessage("Search criteria saved.");
      });
    } catch (err) {
      setError(err instanceof Error ? `Invalid JSON: ${err.message}` : "Invalid JSON.");
    }
  }

  async function runSearch(search: SavedSearch) {
    setBusySearchId(search.id);
    await run(async () => {
      const result = await api.post<{
        imported: number;
        duplicates: number;
        candidates: number;
        per_source: Record<string, number>;
        errors: string[];
      }>(`/api/discovery/searches/${search.id}/run?use_ai=false`);
      searchesLoad.reload();
      const perSource = Object.entries(result.per_source)
        .map(([key, value]) => `${key}: ${value}`)
        .join(", ");
      setMessage(
        `"${search.name}": ${result.imported} new job(s), ${result.duplicates} duplicate(s), ` +
          `${result.candidates} candidate(s). ${perSource}` +
          (result.errors.length ? ` Notes: ${result.errors.join("; ")}` : "")
      );
    });
  }

  async function deleteSearch(search: SavedSearch) {
    if (!window.confirm(`Delete saved search "${search.name}"?`)) return;
    await run(async () => {
      await api.del(`/api/discovery/searches/${search.id}`);
      searchesLoad.reload();
      setMessage("Saved search deleted.");
    });
  }

  async function importUrls() {
    const list = urls
      .split(/\s+/)
      .map((value) => value.trim())
      .filter(Boolean);
    if (!list.length) {
      setError("Paste at least one URL.");
      return;
    }
    await run(async () => {
      const result = await api.post<{
        imported: number;
        duplicates: number;
        errors: string[];
      }>("/api/discovery/import-urls", { urls: list.slice(0, 25) });
      setUrls("");
      setMessage(
        `Imported ${result.imported} job(s); ${result.duplicates} duplicate(s).` +
          (result.errors.length ? ` ${result.errors.length} URL(s) failed.` : "")
      );
    });
  }

  return (
    <div>
      <PageHeader
        title="Discovery"
        subtitle="A resume-derived search runs against public job APIs and ATS boards. LinkedIn and other protected sites are opened for you to search — never scraped."
        actions={
          <Link className="btn" to="/jobs">
            View jobs
          </Link>
        }
      />
      <ErrorBox error={error || criteriaLoad.error || searchesLoad.error} />
      {message && <Notice>{message}</Notice>}

      <div className="split">
        <div>
          <Card title="Resume-derived criteria">
            {criteriaLoad.loading && !criteria ? (
              <Spinner />
            ) : !criteria ? (
              <Empty title="No criteria" />
            ) : (
              <>
                {!criteriaLoad.data?.profile_verified && (
                  <Notice tone="warn">
                    Your profile is not verified. Verify it in <Link to="/profile">Profile</Link>{" "}
                    so discovery uses confirmed facts.
                  </Notice>
                )}
                <div className="grid two">
                  <div>
                    <h3>Titles</h3>
                    <div className="tags" style={{ margin: "6px 0 12px" }}>
                      {(criteria.titles ?? []).map((value: string) => (
                        <span className="tag tag-info" key={value}>
                          {value}
                        </span>
                      ))}
                    </div>
                    <h3>Skills used</h3>
                    <div className="tags" style={{ margin: "6px 0 12px" }}>
                      {(criteria.skills ?? []).slice(0, 12).map((value: string) => (
                        <span className="tag" key={value}>
                          {value}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div>
                    <h3>Locations / regions</h3>
                    <div className="tags" style={{ margin: "6px 0 12px" }}>
                      {[...(criteria.locations ?? []), ...(criteria.regions ?? [])]
                        .filter((value, index, all) => all.indexOf(value) === index)
                        .slice(0, 10)
                        .map((value: string) => (
                          <span className="tag" key={value}>
                            {value}
                          </span>
                        ))}
                    </div>
                    <div className="small muted">
                      Remote only: {criteria.remote_only ? "yes" : "no"} · Role families:{" "}
                      {(criteria.role_families ?? []).join(", ") || "—"}
                    </div>
                  </div>
                </div>
              </>
            )}
          </Card>

          <Card title="Saved searches">
            {!searchesLoad.data?.length ? (
              <Empty title="No saved searches">
                Create one from your resume, then run it to import matching jobs.
              </Empty>
            ) : (
              <div className="list">
                {searchesLoad.data.map((search) => (
                  <div className="list-item" key={search.id} style={{ flexDirection: "column" }}>
                    <div style={{ width: "100%" }}>
                      <div className="row gap wrap">
                        <strong>{search.name}</strong>
                        <Badge tone={search.enabled ? "good" : "neutral"}>
                          {search.enabled ? "enabled" : "disabled"}
                        </Badge>
                        <Badge tone={search.schedule_enabled ? "info" : "neutral"}>
                          {search.schedule_enabled
                            ? `every ${search.interval_hours}h`
                            : "manual only"}
                        </Badge>
                        {search.consecutive_failures > 0 && (
                          <Badge tone="warn">{search.consecutive_failures} failure(s)</Badge>
                        )}
                      </div>
                      <div className="muted small">Sources: {search.sources.join(", ")}</div>
                      <div className="muted small">
                        Last run: {formatDate(search.last_run_at)} ·{" "}
                        {search.last_result?.imported != null
                          ? `${search.last_result.imported} imported / ${search.last_result.duplicates ?? 0} duplicates`
                          : "never run"}
                      </div>
                      <div className="muted small">
                        Next scheduled: {formatDate(search.next_run_at)} · Last success:{" "}
                        {formatDate(search.last_success_at)}
                      </div>
                      <details style={{ marginTop: 8 }}>
                        <summary>Schedule, sources & advanced criteria</summary>
                        <label className="checkbox-line">
                          <input
                            type="checkbox"
                            defaultChecked={search.schedule_enabled}
                            onChange={(event) =>
                              run(() =>
                                patchSearch(search, { schedule_enabled: event.target.checked })
                              )
                            }
                          />
                          Run automatically on a schedule
                        </label>
                        <div className="row gap wrap">
                          <Field label="Interval (hours)">
                            <input
                              type="number"
                              min={1}
                              max={168}
                              defaultValue={search.interval_hours}
                              onBlur={(event) =>
                                run(() =>
                                  patchSearch(search, {
                                    interval_hours: Number(event.target.value),
                                  })
                                )
                              }
                            />
                          </Field>
                          <Field label="Jitter (minutes)">
                            <input
                              type="number"
                              min={0}
                              max={120}
                              defaultValue={search.jitter_minutes}
                              onBlur={(event) =>
                                run(() =>
                                  patchSearch(search, {
                                    jitter_minutes: Number(event.target.value),
                                  })
                                )
                              }
                            />
                          </Field>
                        </div>
                        <Field
                          label="Criteria JSON"
                          hint="titles, skills, locations, regions, min_profile_similarity, salary_floor, posted_within_days, exclude_terms, exclude_ineligible, employment_types, max_results"
                        >
                          <textarea
                            rows={8}
                            className="mono"
                            defaultValue={JSON.stringify(search.criteria, null, 2)}
                            onBlur={(event) => saveCriteria(search, event.target.value)}
                          />
                        </Field>
                        {Object.keys(search.source_health || {}).length > 0 && (
                          <div className="small muted mono">
                            Source health: {JSON.stringify(search.source_health)}
                          </div>
                        )}
                      </details>
                    </div>
                    <div className="row gap wrap" style={{ width: "100%", marginTop: 8 }}>
                      <button
                        className="btn btn-small btn-primary"
                        onClick={() => runSearch(search)}
                        disabled={busy}
                      >
                        {busySearchId === search.id ? "Running…" : "Run now"}
                      </button>
                      <button
                        className="btn btn-small btn-danger"
                        onClick={() => deleteSearch(search)}
                        disabled={busy}
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card title="LinkedIn assist (manual search, user-authorized capture)">
            <p className="help">
              Opens a remote-filtered LinkedIn search. Sign in manually, choose a job, then
              capture that page. No search-result scraping and no automated clicking.
            </p>
            {!linkedinSession ? (
              <button className="btn btn-primary" onClick={openLinkedIn} disabled={busy}>
                Open LinkedIn search
              </button>
            ) : (
              <div className="col">
                <div className="row gap wrap">
                  <Badge tone="info">browser open</Badge>
                  <span className="muted small">{linkedinSession.search_url}</span>
                </div>
                <div className="row gap wrap">
                  <button className="btn btn-small" onClick={captureLinkedIn} disabled={busy}>
                    Capture current job
                  </button>
                  <button
                    className="btn btn-small btn-primary"
                    onClick={importLinkedIn}
                    disabled={busy || !linkedinPreview?.global_ok}
                  >
                    Import worldwide job
                  </button>
                  <button className="btn btn-small" onClick={closeLinkedIn} disabled={busy}>
                    Close browser
                  </button>
                </div>
                <p className="help">
                  Only the LinkedIn job page you explicitly open is read. If it does not say
                  worldwide/global/anywhere, import is blocked.
                </p>
                {linkedinPreview && (
                  <div className="list-item" style={{ flexDirection: "column" }}>
                    <div className="row gap wrap">
                      <strong>{linkedinPreview.title}</strong>
                      <Badge tone={linkedinPreview.global_ok ? "good" : "warn"}>
                        {linkedinPreview.global_ok ? "worldwide remote" : "not global"}
                      </Badge>
                    </div>
                    <div className="small">
                      {linkedinPreview.company} · {linkedinPreview.location} ·{" "}
                      {linkedinPreview.work_mode}
                    </div>
                    <div className="small muted">{linkedinPreview.global_reason}</div>
                    {linkedinPreview.easy_apply && (
                      <div className="notice notice-warn">
                        LinkedIn shows Easy Apply. AutoApply will not submit through LinkedIn;
                        use the external apply link/listing manually.
                      </div>
                    )}
                    {linkedinPreview.external_apply_url ? (
                      <a href={linkedinPreview.external_apply_url} target="_blank" rel="noreferrer">
                        External apply: {linkedinPreview.external_apply_url.slice(0, 90)}
                      </a>
                    ) : (
                      <div className="help">No external apply URL visible on the captured page.</div>
                    )}
                    <div className="small" style={{ whiteSpace: "pre-wrap", maxHeight: 160, overflow: "auto" }}>
                      {(linkedinPreview.description || "").slice(0, 700)}
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>

          <Card title="Search sites manually (user-driven)">
            <div className="grid two">
              {(linksLoad.data ?? []).map((link) => (
                <div key={link.name} className="list-item" style={{ flexDirection: "column" }}>
                  <strong>{link.name}</strong>
                  <a href={link.url} target="_blank" rel="noreferrer">
                    {link.url.slice(0, 80)}…
                  </a>
                  <span className="muted small">{link.note}</span>
                </div>
              ))}
            </div>
          </Card>

          <Card title="Bulk URL import">
            <Field label="One URL per line" hint="Up to 25. Private/local addresses are rejected.">
              <textarea
                rows={5}
                value={urls}
                onChange={(event) => setUrls(event.target.value)}
                placeholder="https://company.example/careers/role&#10;https://boards.greenhouse.io/company/jobs/123"
              />
            </Field>
            <button className="btn btn-primary" onClick={importUrls} disabled={busy}>
              Import URLs
            </button>
          </Card>
        </div>

        <div>
          <Card title="Autopilot">
            {!autoForm ? (
              <Spinner />
            ) : (
              <>
                <div className="row gap wrap" style={{ marginBottom: 8 }}>
                  <Badge tone={autoForm.enabled ? "good" : "neutral"}>
                    {autoForm.enabled ? "enabled" : "disabled"}
                  </Badge>
                  <span className="muted small">
                    {automationLoad.data?.shortlisted_jobs ?? 0} shortlisted ·{" "}
                    {automationLoad.data?.draft_documents ?? 0} drafts to review
                  </span>
                </div>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={autoForm.enabled}
                    onChange={(event) => patchAuto("enabled", event.target.checked)}
                  />
                  Enable autonomous triage and preparation
                </label>
                <div className="form-grid">
                  <Field label="Minimum fit score">
                    <input
                      type="number"
                      min={0}
                      max={100}
                      value={autoForm.min_fit}
                      onChange={(event) => patchAuto("min_fit", Number(event.target.value))}
                    />
                  </Field>
                  <Field label="Draft documents per batch">
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={autoForm.docs_per_batch}
                      onChange={(event) =>
                        patchAuto("docs_per_batch", Number(event.target.value))
                      }
                    />
                  </Field>
                  <Field label="Discovery interval (hours)">
                    <input
                      type="number"
                      min={1}
                      max={168}
                      value={autoForm.interval_hours}
                      onChange={(event) =>
                        patchAuto("interval_hours", Number(event.target.value))
                      }
                    />
                  </Field>
                  <Field label="Jitter (minutes)">
                    <input
                      type="number"
                      min={0}
                      max={120}
                      value={autoForm.jitter_minutes}
                      onChange={(event) =>
                        patchAuto("jitter_minutes", Number(event.target.value))
                      }
                    />
                  </Field>
                </div>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={autoForm.auto_shortlist}
                    onChange={(event) => patchAuto("auto_shortlist", event.target.checked)}
                  />
                  Auto-shortlist relevant jobs by fit, title and eligibility
                </label>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={autoForm.auto_generate_documents}
                    onChange={(event) =>
                      patchAuto("auto_generate_documents", event.target.checked)
                    }
                  />
                  Prepare CV / cover letter / answer drafts automatically
                </label>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={autoForm.auto_approve_clean_documents}
                    onChange={(event) =>
                      patchAuto("auto_approve_clean_documents", event.target.checked)
                    }
                  />
                  Auto-approve drafts with no grounding issues (CV + cover letter)
                </label>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={autoForm.keep_discovery_running}
                    onChange={(event) =>
                      patchAuto("keep_discovery_running", event.target.checked)
                    }
                  />
                  Keep all saved searches scheduled
                </label>
                <Field label="Allowed eligibility">
                  <div className="row gap wrap">
                    {["worldwide", "regional", "unknown", "country_specific", "not_remote"].map(
                      (value) => (
                        <label className="checkbox-line" key={value}>
                          <input
                            type="checkbox"
                            checked={autoForm.allowed_eligibility.includes(value)}
                            onChange={(event) =>
                              patchAuto(
                                "allowed_eligibility",
                                event.target.checked
                                  ? [...autoForm.allowed_eligibility, value]
                                  : autoForm.allowed_eligibility.filter((item) => item !== value)
                              )
                            }
                          />
                          {value.replaceAll("_", " ")}
                        </label>
                      )
                    )}
                  </div>
                </Field>
                <Field
                  label="Excluded title terms"
                  hint="Comma-separated. Prevents intern, frontend, sales, etc. from being shortlisted."
                >
                  <input
                    value={autoForm.exclude_title_terms.join(", ")}
                    onChange={(event) =>
                      patchAuto(
                        "exclude_title_terms",
                        event.target.value
                          .split(",")
                          .map((item) => item.trim())
                          .filter(Boolean)
                      )
                    }
                  />
                </Field>
                {automationLoad.data?.last_result?.ran_at && (
                  <p className="muted small">
                    Last run {formatDate(automationLoad.data.last_result.ran_at)}:{" "}
                    {automationLoad.data.last_result.shortlisted ?? 0} shortlisted,{" "}
                    {automationLoad.data.last_result.documents_generated ?? 0} drafts created.
                  </p>
                )}
                <div className="row gap wrap">
                  <button className="btn btn-primary" onClick={saveAutomation} disabled={busy}>
                    Save autopilot
                  </button>
                  <button className="btn" onClick={runAutopilot} disabled={busy}>
                    Run autopilot now
                  </button>
                </div>
                <p className="help" style={{ marginTop: 8 }}>
                  Autopilot can auto-approve clean drafts and mark jobs ready-to-apply. It never
                  submits applications, sends emails, or handles CAPTCHA/legal declarations.
                </p>
              </>
            )}
          </Card>

          <Card title="Create a search from your resume">
            <Field label="Search name">
              <input value={name} onChange={(event) => setName(event.target.value)} />
            </Field>
            <Field label="Sources">
              <div className="col" style={{ gap: 2 }}>
                {sources.map((source) => (
                  <label className="checkbox-line" key={source.key}>
                    <input
                      type="checkbox"
                      checked={selectedSources.includes(source.key)}
                      onChange={(event) =>
                        setSelectedSources(
                          event.target.checked
                            ? [...selectedSources, source.key]
                            : selectedSources.filter((key) => key !== source.key)
                        )
                      }
                    />
                    <span>
                      <strong>{source.label}</strong>
                      <span className="muted small"> — {source.note}</span>
                    </span>
                  </label>
                ))}
              </div>
            </Field>
            <Field label="Max jobs per run">
              <input
                type="number"
                min={5}
                max={200}
                value={maxResults}
                onChange={(event) => setMaxResults(Number(event.target.value))}
              />
            </Field>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={scheduleEnabled}
                onChange={(event) => setScheduleEnabled(event.target.checked)}
              />
              Run this search automatically
            </label>
            <div className="row gap wrap">
              <Field label="Interval (hours)">
                <input
                  type="number"
                  min={1}
                  max={168}
                  value={intervalHours}
                  onChange={(event) => setIntervalHours(Number(event.target.value))}
                />
              </Field>
              <Field label="Random jitter (minutes)">
                <input
                  type="number"
                  min={0}
                  max={120}
                  value={jitterMinutes}
                  onChange={(event) => setJitterMinutes(Number(event.target.value))}
                />
              </Field>
            </div>
            <button
              className="btn btn-primary"
              onClick={createSearch}
              disabled={busy || !selectedSources.length}
            >
              Create from resume
            </button>
            <p className="help" style={{ marginTop: 8 }}>
              Discovery uses your profile as a broad source seed, then filters and ranks candidates
              by job-description-to-profile similarity — not a keyword checklist. The similarity
              threshold is editable in Criteria JSON as <code>min_profile_similarity</code>. Scheduled
              runs use polite jitter, per-domain pacing and exponential backoff on failures.
            </p>
            {sourcesLoad.data?.note && <p className="help">{sourcesLoad.data.note}</p>}
          </Card>

          <Card title="Sources & compliance">
            <p className="help">
              Disable any source you do not want contacted. Disabled sources are recorded with a
              reason and skipped by scheduled runs.
            </p>
            {sources.map((source) => (
              <div key={source.key} style={{ marginBottom: 10 }}>
                <label className="checkbox-line" style={{ marginBottom: 2 }}>
                  <input
                    type="checkbox"
                    checked={source.enabled}
                    onChange={(event) => toggleSource(source, event.target.checked)}
                  />
                  <span>
                    <strong>{source.label}</strong>
                    <span className="muted small"> ({source.kind})</span>
                  </span>
                </label>
                <div className="help">{source.note}</div>
                {!source.enabled && (
                  <div className="help">Disabled: {source.disabled_reason || "no reason recorded"}</div>
                )}
              </div>
            ))}
          </Card>

          <Card title="Google Jobs (optional SerpAPI)">
            <p className="help">
              Automated Google Jobs requires a SerpAPI key and is used as a search API, not by
              scraping Google result pages. The free SerpAPI plan includes 250 searches per month;
              the source pauses automatically until the next month after that. Indeed and LinkedIn
              remain manual search links.
            </p>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={webForm.enabled}
                onChange={(event) => setWebForm({ ...webForm, enabled: event.target.checked })}
              />
              Enable Google Jobs source
            </label>
            <Field
              label="SerpAPI key"
              hint={webSearchLoad.data?.has_key ? "A key is stored. Leave blank to keep it." : undefined}
            >
              <input
                type="password"
                value={webForm.api_key}
                onChange={(event) => setWebForm({ ...webForm, api_key: event.target.value })}
                autoComplete="off"
              />
            </Field>
            <div className="row gap wrap">
              <Field label="gl">
                <input
                  value={webForm.gl}
                  onChange={(event) => setWebForm({ ...webForm, gl: event.target.value })}
                />
              </Field>
              <Field label="hl">
                <input
                  value={webForm.hl}
                  onChange={(event) => setWebForm({ ...webForm, hl: event.target.value })}
                />
              </Field>
            </div>
            <button className="btn" onClick={saveWebSearch} disabled={busy}>
              Save Google Jobs settings
            </button>
            <p className="help">
              Status: {webSearchLoad.data?.has_key ? "key stored" : "no key"}
              {webSearchLoad.data?.usage
                ? ` · ${webSearchLoad.data.usage.used}/${webSearchLoad.data.usage.limit} free searches used this month`
                : ""}
              {webSearchLoad.data?.usage
                ? ` · resets ${webSearchLoad.data.usage.resets_on}`
                : ""}
            </p>
          </Card>

          <Card title="CSV pipeline">
            <p className="help">
              <code>data/exports/jobs.csv</code> is updated automatically after discovery and
              startup imports. It upserts by job identity and writes atomically.
            </p>
            <div className="row gap wrap">
              <a className="btn" href="/api/exports/jobs.csv">
                Download jobs.csv
              </a>
              <button className="btn" onClick={() => exportCsv(false)} disabled={busy}>
                Rebuild CSV
              </button>
              <button className="btn" onClick={() => exportCsv(true)} disabled={busy}>
                Dated snapshot
              </button>
            </div>
            <div className="divider" />
            <button className="btn" onClick={resolveRoutes} disabled={busy}>
              Resolve pending application routes
            </button>
            <p className="help" style={{ marginTop: 6 }}>
              Resolves employer/ATS apply links for unresolved jobs. Ordinary HTTP redirects only;
              no apply buttons are clicked.
            </p>
          </Card>

          <Card title="What is not automated">
            <ul className="small" style={{ paddingLeft: 18 }}>
              <li>LinkedIn, Indeed, Wellfound and similar sites are opened as searches only.</li>
              <li>No login, CAPTCHA, paywall or anti-bot bypass.</li>
              <li>ATS imports use public Greenhouse, Lever and Ashby board APIs.</li>
              <li>Every imported job is reviewed by you before any document or email is sent.</li>
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
