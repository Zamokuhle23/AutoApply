import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, friendlyError } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Field,
  Notice,
  Score,
  Spinner,
  statusTone,
  useLoad,
} from "../components/ui";
import type { BrowserSession, Job, JobDocument } from "../types";

const KIND_LABEL: Record<string, string> = {
  cv: "Tailored CV",
  cover_letter: "Cover letter",
  answers: "Application answers",
};

export default function JobDetail() {
  const { id } = useParams();
  const jobId = Number(id);
  const navigate = useNavigate();

  const jobLoad = useLoad(() => api.get<Job>(`/api/jobs/${jobId}`), [jobId]);
  const docsLoad = useLoad(
    () => api.get<JobDocument[]>(`/api/documents?job_id=${jobId}`),
    [jobId]
  );
  const tasksLoad = useLoad(
    () =>
      api.get<{
        tasks: Array<{
          task: string;
          provider: { configured: boolean; name?: string; model?: string; is_local?: boolean };
        }>;
      }>("/api/providers/tasks"),
    []
  );
  const job = jobLoad.data;

  function routingFor(task: string) {
    return tasksLoad.data?.tasks.find((entry) => entry.task === task)?.provider;
  }

  const writingRouting = ["cv_tailoring", "cover_letter", "application_answers"]
    .map((task) => ({ task, provider: routingFor(task) }))
    .filter((entry) => entry.provider?.configured);
  const remoteWriting = writingRouting.filter((entry) => entry.provider?.is_local === false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [kinds, setKinds] = useState<string[]>(["cv", "cover_letter", "answers"]);
  const [tone, setTone] = useState("professional");
  const [length, setLength] = useState("concise");
  const [session, setSession] = useState<BrowserSession | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [typed, setTyped] = useState("");
  const [screenshotVersion, setScreenshotVersion] = useState(Date.now());
  const [routeUrl, setRouteUrl] = useState("");
  const [routeType, setRouteType] = useState("APPLY_EXTERNALLY");

  useEffect(() => {
    if (job) {
      setRouteUrl(job.external_apply_url || job.application_url || "");
      setRouteType(
        job.application_route && job.application_route !== "UNKNOWN"
          ? job.application_route
          : "APPLY_EXTERNALLY"
      );
    }
  }, [job?.id]);

  function flash(text: string) {
    setMessage(text);
    setError(null);
  }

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
    }
  }

  async function analyze() {
    await run(async () => {
      const updated = await api.post<Job>(`/api/jobs/${jobId}/analyze?use_ai=true`);
      jobLoad.setData(updated);
      flash(
        `Analysis complete. Score ${updated.fit_score ?? "—"}/100 based on evidence in your profile.`
      );
    });
  }

  async function setStatus(status: string) {
    await run(async () => {
      const updated = await api.patch<Job>(`/api/jobs/${jobId}`, { status });
      jobLoad.setData(updated);
      flash(`Job marked as ${status.replaceAll("_", " ")}.`);
    });
  }

  async function removeJob() {
    if (!window.confirm("Delete this job and its documents? This cannot be undone.")) return;
    await run(async () => {
      await api.del(`/api/jobs/${jobId}?confirm=DELETE`);
      navigate("/jobs");
    });
  }

  async function generate() {
    if (!kinds.length) {
      setError("Select at least one document to generate.");
      return;
    }
    await run(async () => {
      const result = await api.post<{ documents: JobDocument[] }>("/api/documents/generate", {
        job_id: jobId,
        kinds,
        tone,
        length,
        regional_spelling: "en-US",
      });
      docsLoad.reload();
      jobLoad.reload();
      flash(
        `${result.documents.length} draft document(s) generated. Review them in Documents before approving.`
      );
    });
  }

  async function approveDocument(documentId: number) {
    await run(async () => {
      await api.post(`/api/documents/${documentId}/approve`);
      docsLoad.reload();
      flash("Document approved. It can now be attached to an application.");
    });
  }

  async function deleteDocument(documentId: number) {
    if (!window.confirm("Delete this draft document?")) return;
    await run(async () => {
      await api.del(`/api/documents/${documentId}?confirm=DELETE`);
      docsLoad.reload();
      flash("Draft deleted.");
    });
  }

  async function startBrowser() {
    await run(async () => {
      const result = await api.post<BrowserSession>("/api/browser/sessions", {
        job_id: jobId,
        headed: true,
      });
      setSession(result);
      setScreenshotVersion(Date.now());
      jobLoad.reload();
      flash(result.message ?? "Browser opened.");
    });
  }

  async function approveRoute() {
    await run(async () => {
      const updated = await api.post<Job>(`/api/jobs/${jobId}/route`, {
        application_url: routeUrl,
        route: routeType,
      });
      jobLoad.setData(updated);
      flash("Application route approved. Autonomy may proceed if all other checks pass.");
    });
  }

  async function resolveRoute() {
    await run(async () => {
      const updated = await api.post<Job>(`/api/jobs/${jobId}/resolve`);
      jobLoad.setData(updated);
      flash(
        `Route resolution: ${updated.route_resolution_status} · ${updated.application_route}` +
          (updated.external_apply_url ? ` · ${updated.external_apply_url}` : "")
      );
    });
  }

  async function createApplicationRecord() {
    await run(async () => {
      const application = await api.post<{ id: number }>("/api/applications", { job_id: jobId });
      jobLoad.reload();
      flash(
        `Application record #${application.id} created. You can track it under Applications, ` +
          "including applications you submit yourself."
      );
    });
  }

  async function fillBrowser() {
    if (!session) return;
    await run(async () => {
      const result = await api.post<BrowserSession>(
        `/api/browser/sessions/${session.session_id}/fill`
      );
      setSession(result);
      setScreenshotVersion(Date.now());
      flash(result.message ?? "Known fields filled. Review the browser before submitting.");
    });
  }

  async function recheckBrowser() {
    if (!session) return;
    await run(async () => {
      const result = await api.post<BrowserSession>(
        `/api/browser/sessions/${session.session_id}/recheck`
      );
      setSession(result);
      setScreenshotVersion(Date.now());
      flash(result.message ?? "Rechecked.");
    });
  }

  async function submitBrowser() {
    if (!session) return;
    await run(async () => {
      const result = await api.post<BrowserSession>(
        `/api/browser/sessions/${session.session_id}/submit`,
        { confirm: confirmed, typed_confirmation: typed }
      );
      setSession(result);
      setScreenshotVersion(Date.now());
      docsLoad.reload();
      flash(result.message ?? (result.verified ? "Submitted." : "Submission not verified."));
      if (result.verified) {
        setConfirmed(false);
        setTyped("");
        jobLoad.reload();
      }
    });
  }

  async function closeBrowser() {
    if (!session) return;
    await run(async () => {
      await api.post(`/api/browser/sessions/${session.session_id}/close`);
      setSession(null);
      flash("Browser session closed. The browser profile keeps your logins.");
    });
  }

  if (jobLoad.loading && !job) return <Spinner />;
  if (!job) {
    return (
      <div>
        <ErrorBox error={jobLoad.error} />
        <Card>
          <Empty title="Job not found">
            <Link to="/jobs">Back to jobs</Link>
          </Empty>
        </Card>
      </div>
    );
  }

  const fit = job.fit;
  const breakdownLabels: Array<[string, string]> = [
    ["skills", "Skills"],
    ["experience", "Experience"],
    ["education", "Education"],
    ["location", "Location"],
    ["seniority", "Seniority"],
    ["preferred", "Preferred"],
  ];

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="row gap wrap" style={{ marginBottom: 6 }}>
            <Link to="/jobs" className="btn btn-small">
              ← Jobs
            </Link>
            <Badge tone={statusTone(job.status)}>{job.status.replaceAll("_", " ")}</Badge>
            <Badge tone="neutral">{job.source}</Badge>
            {job.startup && (
              <Badge tone="info">{job.funding_round || "recently funded"} startup</Badge>
            )}
          </div>
          <h1>{job.title || "(untitled role)"}</h1>
          <p className="muted">
            {job.company} · {job.location || "Location not stated"} · {job.work_mode}
            {job.startup && job.funding_date ? ` · funded ${job.funding_date}` : ""}
            {job.salary_min || job.salary_max
              ? ` · ${job.currency} ${job.salary_min ?? "?"}–${job.salary_max ?? "?"}`
              : ""}
          </p>
        </div>
        <div className="row gap wrap">
          <button className="btn btn-primary" onClick={analyze} disabled={busy}>
            {busy ? "Working…" : "Analyze fit"}
          </button>
          {job.application_url && (
            <a className="btn" href={job.application_url} target="_blank" rel="noreferrer">
              Open posting
            </a>
          )}
          <button className="btn" onClick={() => setStatus("shortlisted")} disabled={busy}>
            Shortlist
          </button>
          <button className="btn" onClick={() => setStatus("ready_to_apply")} disabled={busy}>
            Ready to apply
          </button>
          {job.application_id ? (
            <Link className="btn" to="/applications">
              Application #{job.application_id}
            </Link>
          ) : (
            <button className="btn" onClick={createApplicationRecord} disabled={busy}>
              Create application record
            </button>
          )}
          <Link className="btn" to={`/outreach?job_id=${jobId}`}>
            Email founder / HR
          </Link>
          <button
            className="btn btn-danger"
            onClick={() => setStatus("rejected_by_user")}
            disabled={busy}
          >
            Reject
          </button>
        </div>
      </div>

      <ErrorBox error={error || jobLoad.error} />
      {message && <Notice>{message}</Notice>}

      <div className="split">
        <div>
          <Card
            title="Fit assessment"
            actions={fit?.score !== undefined && <Score value={job.fit_score} />}
          >
            {job.fit_score === null ? (
              <Empty title="Not analyzed yet">
                Run analysis to get an evidence-based score. It is an estimate, not a hiring
                probability.
              </Empty>
            ) : (
              <>
                <div className="row gap wrap" style={{ marginBottom: 10 }}>
                  <Badge
                    tone={
                      fit.recommendation === "strong_match"
                        ? "good"
                        : fit.recommendation === "poor_match"
                          ? "bad"
                          : "warn"
                    }
                  >
                    {String(fit.recommendation).replaceAll("_", " ")}
                  </Badge>
                  <span className="muted small">Method: {fit.method}</span>
                </div>
                <p>{fit.summary}</p>
                <div className="grid two" style={{ marginTop: 12 }}>
                  {breakdownLabels.map(([key, label]) => {
                    const value = Number(fit.breakdown?.[key] ?? 0);
                    const tone = value >= 0.75 ? "good" : value >= 0.4 ? "warn" : "bad";
                    return (
                      <div key={key}>
                        <div className="row" style={{ justifyContent: "space-between" }}>
                          <span className="small">{label}</span>
                          <span className="muted small">{Math.round(value * 100)}%</span>
                        </div>
                        <div className={`bar ${tone}`}>
                          <span style={{ width: `${Math.round(value * 100)}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
                <div className="divider" />
                <div className="grid two">
                  <div>
                    <h3>Supporting evidence</h3>
                    {fit.strong_evidence?.length ? (
                      <ul style={{ paddingLeft: 18, margin: "8px 0", fontSize: 12.5 }}>
                        {fit.strong_evidence.map((item, index) => (
                          <li key={index}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted small">None identified.</p>
                    )}
                  </div>
                  <div>
                    <h3>Missing mandatory</h3>
                    {fit.missing_mandatory?.length ? (
                      <ul style={{ paddingLeft: 18, margin: "8px 0", fontSize: 12.5 }}>
                        {fit.missing_mandatory.map((item, index) => (
                          <li key={index}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted small">Nothing missing that the listing stated.</p>
                    )}
                  </div>
                  <div>
                    <h3>Weak or uncertain</h3>
                    {fit.weak_evidence?.length ? (
                      <ul style={{ paddingLeft: 18, margin: "8px 0", fontSize: 12.5 }}>
                        {fit.weak_evidence.map((item, index) => (
                          <li key={index}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted small">None.</p>
                    )}
                  </div>
                  <div>
                    <h3>Needs your confirmation</h3>
                    {fit.unknown_information?.length ? (
                      <ul style={{ paddingLeft: 18, margin: "8px 0", fontSize: 12.5 }}>
                        {fit.unknown_information.map((item, index) => (
                          <li key={index}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted small">None.</p>
                    )}
                  </div>
                </div>
                <p className="help" style={{ marginTop: 8 }}>
                  {fit.disclaimer}
                </p>
              </>
            )}
          </Card>

          <Card
            title="Application route & global eligibility"
            actions={
              <button className="btn btn-small" onClick={resolveRoute} disabled={busy}>
                Resolve route
              </button>
            }
          >
            <div className="row gap wrap" style={{ marginBottom: 8 }}>
              <Badge
                tone={
                  job.application_route === "APPLY_EXTERNALLY"
                    ? "good"
                    : job.application_route === "QUICK_APPLY"
                      ? "info"
                      : "neutral"
                }
              >
                {job.application_route.replaceAll("_", " ")}
              </Badge>
              <Badge tone="neutral">{job.route_resolution_status}</Badge>
              <Badge
                tone={
                  job.global_remote_eligibility === "worldwide"
                    ? "good"
                    : ["regional", "country_specific", "not_remote"].includes(
                          job.global_remote_eligibility
                        )
                      ? "warn"
                      : "neutral"
                }
              >
                {job.global_remote_eligibility.replaceAll("_", " ")}
              </Badge>
              {job.application_provider && (
                <span className="muted small">Provider: {job.application_provider}</span>
              )}
            </div>
            <p className="small">{job.application_route_evidence || "No route evidence yet."}</p>
            <div className="small muted">
              Listing:{" "}
              {job.listing_url ? (
                <a href={job.listing_url} target="_blank" rel="noreferrer">
                  {job.listing_url.slice(0, 90)}
                </a>
              ) : (
                "—"
              )}
            </div>
            <div className="small muted">
              External apply:{" "}
              {job.external_apply_url ? (
                <a href={job.external_apply_url} target="_blank" rel="noreferrer">
                  {job.external_apply_url.slice(0, 90)}
                </a>
              ) : (
                "not resolved"
              )}
            </div>
            {job.company_careers_url && (
              <div className="small muted">
                Careers:{" "}
                <a href={job.company_careers_url} target="_blank" rel="noreferrer">
                  {job.company_careers_url.slice(0, 90)}
                </a>
              </div>
            )}
            <div className="divider" />
            <h3>Set route manually</h3>
            <p className="help">
              Paste the employer/ATS application URL if automatic resolution is blocked or ambiguous.
              Autonomy will only use a resolved route.
            </p>
            <Field label="Application URL">
              <input
                value={routeUrl}
                onChange={(event) => setRouteUrl(event.target.value)}
                placeholder="https://jobs.lever.co/company/role"
              />
            </Field>
            <Field label="Route">
              <select value={routeType} onChange={(event) => setRouteType(event.target.value)}>
                <option value="APPLY_EXTERNALLY">Apply externally (employer/ATS)</option>
                <option value="QUICK_APPLY">Quick apply (platform flow)</option>
                <option value="UNKNOWN">Unknown</option>
              </select>
            </Field>
            <button className="btn btn-small" onClick={approveRoute} disabled={busy}>
              Save & approve route
            </button>
            <div className="divider" />
            <h3>Eligibility evidence</h3>
            {job.eligibility?.countries?.length ? (
              <div className="small">Countries/scope: {job.eligibility.countries.join(", ")}</div>
            ) : null}
            {job.eligibility?.regions?.length ? (
              <div className="small">Regions: {job.eligibility.regions.join(", ")}</div>
            ) : null}
            {job.eligibility?.timezone_requirements?.length ? (
              <div className="small">
                Timezone: {job.eligibility.timezone_requirements.join("; ")}
              </div>
            ) : null}
            {job.eligibility?.sponsorship ? (
              <div className="small">Sponsorship: {job.eligibility.sponsorship}</div>
            ) : null}
            {job.eligibility?.notes?.length ? (
              <ul className="small" style={{ paddingLeft: 18 }}>
                {job.eligibility.notes.map((note: string, index: number) => (
                  <li key={index}>{note}</li>
                ))}
              </ul>
            ) : (
              <p className="muted small">No eligibility statement detected; treated as unknown.</p>
            )}
          </Card>

          <Card title="Structured requirements">
            <div className="grid two">
              <div>
                <h3>Technical skills</h3>
                <div className="tags" style={{ margin: "6px 0 14px" }}>
                  {job.requirements?.technical_skills?.length ? (
                    job.requirements.technical_skills.map((skill) => (
                      <span className="tag tag-info" key={skill}>
                        {skill}
                      </span>
                    ))
                  ) : (
                    <span className="muted small">Not extracted.</span>
                  )}
                </div>
                <h3>Mandatory</h3>
                <ul style={{ paddingLeft: 18, fontSize: 12.5 }}>
                  {job.requirements?.mandatory_requirements?.length ? (
                    job.requirements.mandatory_requirements.map((item, index) => (
                      <li key={index}>{item}</li>
                    ))
                  ) : (
                    <li className="muted">Not extracted.</li>
                  )}
                </ul>
              </div>
              <div>
                <h3>Preferred</h3>
                <ul style={{ paddingLeft: 18, fontSize: 12.5 }}>
                  {job.requirements?.preferred_requirements?.length ? (
                    job.requirements.preferred_requirements.map((item, index) => (
                      <li key={index}>{item}</li>
                    ))
                  ) : (
                    <li className="muted">Not extracted.</li>
                  )}
                </ul>
                <h3 style={{ marginTop: 12 }}>Application questions</h3>
                <ul style={{ paddingLeft: 18, fontSize: 12.5 }}>
                  {job.requirements?.application_questions?.length ? (
                    job.requirements.application_questions.map((item, index) => (
                      <li key={index}>{item}</li>
                    ))
                  ) : (
                    <li className="muted">None detected.</li>
                  )}
                </ul>
              </div>
            </div>
            <div className="row gap wrap small muted" style={{ marginTop: 10 }}>
              <span>Extraction: {job.requirements?.extraction_method || "—"}</span>
              {job.requirements?.min_years_experience != null && (
                <span>Min years: {job.requirements.min_years_experience}</span>
              )}
              {job.requirements?.experience_level && (
                <span>Level: {job.requirements.experience_level}</span>
              )}
            </div>
            <details style={{ marginTop: 12 }}>
              <summary>Original description</summary>
              <div className="small" style={{ whiteSpace: "pre-wrap", maxHeight: 400, overflow: "auto" }}>
                {job.description || "No description."}
              </div>
            </details>
          </Card>

          <Card title="Job description">
            <div className="small" style={{ whiteSpace: "pre-wrap" }}>
              {job.description || "No description stored."}
            </div>
            <div className="row gap wrap" style={{ marginTop: 14 }}>
              <Field label="Your notes" className="grow">
                <textarea
                  rows={3}
                  defaultValue={job.user_notes}
                  onBlur={async (event) => {
                    if (event.target.value !== job.user_notes) {
                      await api.patch(`/api/jobs/${jobId}`, { user_notes: event.target.value });
                      jobLoad.reload();
                    }
                  }}
                />
              </Field>
            </div>
            <button className="btn btn-danger btn-small" onClick={removeJob}>
              Delete job
            </button>
          </Card>
        </div>

        <div>
          <Card title="Generate documents">
            <div className="col">
              {(["cv", "cover_letter", "answers"] as const).map((kind) => (
                <label className="checkbox-line" key={kind}>
                  <input
                    type="checkbox"
                    checked={kinds.includes(kind)}
                    onChange={(event) =>
                      setKinds(
                        event.target.checked ? [...kinds, kind] : kinds.filter((item) => item !== kind)
                      )
                    }
                  />
                  {KIND_LABEL[kind]}
                </label>
              ))}
              <div className="row gap wrap">
                <Field label="Tone">
                  <select value={tone} onChange={(event) => setTone(event.target.value)}>
                    <option value="professional">Professional</option>
                    <option value="direct">Direct</option>
                    <option value="warm">Warm</option>
                  </select>
                </Field>
                <Field label="Length">
                  <select value={length} onChange={(event) => setLength(event.target.value)}>
                    <option value="concise">Concise</option>
                    <option value="standard">Standard</option>
                    <option value="detailed">Detailed</option>
                  </select>
                </Field>
              </div>
              <button className="btn btn-primary" onClick={generate} disabled={busy}>
                Generate drafts
              </button>
              <div className="small" style={{ marginTop: 4 }}>
                {writingRouting.length === 0 ? (
                  <span className="muted">
                    No AI provider routed for writing: deterministic drafts will be created from
                    verified profile facts.
                  </span>
                ) : (
                  <div className="col" style={{ gap: 2 }}>
                    {writingRouting.map(({ task, provider }) => (
                      <span key={task} className="muted">
                        {task.replaceAll("_", " ")} → {provider?.name}
                        {provider?.is_local ? " (local)" : " (remote)"}
                      </span>
                    ))}
                    {remoteWriting.length > 0 && (
                      <span style={{ color: "#8a5a00" }}>
                        Remote providers receive your verified profile and the job description.
                        Enable local-only mode to prevent this.
                      </span>
                    )}
                  </div>
                )}
              </div>
              <p className="help">
                Drafts stay unapproved until you review them. Only verified profile facts are used.
              </p>
            </div>
          </Card>

          <Card title="Documents for this job">
            {!docsLoad.data?.length ? (
              <Empty title="No documents yet" />
            ) : (
              <div className="list">
                {docsLoad.data.map((document) => (
                  <div key={document.id} className="list-item">
                    <div>
                      <div className="row gap wrap">
                        <strong>{document.title}</strong>
                        <Badge tone={document.status === "approved" ? "good" : "info"}>
                          {document.status}
                        </Badge>
                        <span className="muted small">v{document.version}</span>
                      </div>
                      <div className="muted small">
                        {document.change_summary}
                        {document.provider_name
                          ? ` · ${document.provider_name}${document.model ? ` / ${document.model}` : ""}`
                          : " · heuristic"}
                      </div>
                      {document.issues?.length > 0 && (
                        <div className="small" style={{ color: "#8a5a00", marginTop: 4 }}>
                          {document.issues.length} review note(s) — see Documents.
                        </div>
                      )}
                    </div>
                    <div className="col" style={{ minWidth: 120 }}>
                      {document.status !== "approved" && (
                        <button
                          className="btn btn-small btn-primary"
                          onClick={() => approveDocument(document.id)}
                        >
                          Approve
                        </button>
                      )}
                      <button
                        className="btn btn-small"
                        onClick={() =>
                          window.open(
                            `/api/documents/${document.id}/download?format=docx`,
                            "_blank"
                          )
                        }
                      >
                        DOCX
                      </button>
                      <button
                        className="btn btn-small"
                        onClick={() =>
                          window.open(
                            `/api/documents/${document.id}/download?format=pdf`,
                            "_blank"
                          )
                        }
                      >
                        PDF
                      </button>
                      {document.status !== "approved" && (
                        <button
                          className="btn btn-small btn-danger"
                          onClick={() => deleteDocument(document.id)}
                        >
                          Delete
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div style={{ marginTop: 10 }}>
              <Link className="btn btn-small" to="/documents">
                Review & edit documents
              </Link>
            </div>
          </Card>

          <Card title="Browser-assisted application">
            {!job.application_url && (
              <p className="muted small">
                Add an application URL to this job before using the browser assistant.
              </p>
            )}
            {!session ? (
              <div className="col">
                <button
                  className="btn btn-primary"
                  onClick={startBrowser}
                  disabled={busy || !job.application_url}
                >
                  Open controlled browser
                </button>
                <p className="help">
                  A visible Chromium window opens with a persistent profile. Known fields are filled
                  only after you ask. CAPTCHA, MFA and legal consent are never touched — you complete
                  those yourself and then recheck.
                </p>
              </div>
            ) : (
              <div className="col">
                <div className="row gap wrap">
                  <Badge tone={statusTone(session.status)}>{session.status}</Badge>
                  <span className="muted small">{session.url}</span>
                </div>
                {session.paused_reason && (
                  <Notice tone="warn">{session.paused_reason}</Notice>
                )}
                <div className="row gap wrap">
                  <button className="btn btn-small" onClick={fillBrowser} disabled={busy}>
                    Fill known fields
                  </button>
                  <button className="btn btn-small" onClick={recheckBrowser} disabled={busy}>
                    I solved it / recheck
                  </button>
                  <button className="btn btn-small" onClick={closeBrowser} disabled={busy}>
                    Close browser
                  </button>
                </div>
                {session.filled?.length > 0 && (
                  <div>
                    <h3>Filled ({session.filled.length})</h3>
                    <ul className="small" style={{ paddingLeft: 18 }}>
                      {session.filled.map((item, index) => (
                        <li key={index}>
                          {item.label}: <span className="muted">{item.value}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {session.skipped?.length > 0 && (
                  <details>
                    <summary>Left for you ({session.skipped.length})</summary>
                    <ul className="small" style={{ paddingLeft: 18 }}>
                      {session.skipped.map((item, index) => (
                        <li key={index}>
                          {item.label}: <span className="muted">{item.reason}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {session.has_screenshot && (
                  <img
                    className="screenshot"
                    alt="Application form screenshot"
                    src={`/api/browser/sessions/${session.session_id}/screenshot?v=${screenshotVersion}`}
                  />
                )}
                <div className="divider" />
                <h3>Final submission</h3>
                <p className="help">
                  Submission is never automatic. Confirm that you reviewed the application, then
                  type SUBMIT. The app only marks it submitted if a success state is observed.
                </p>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(event) => setConfirmed(event.target.checked)}
                  />
                  I reviewed the company, role, documents and form answers in the browser.
                </label>
                <Field label="Type SUBMIT to confirm">
                  <input value={typed} onChange={(event) => setTyped(event.target.value)} />
                </Field>
                <button
                  className="btn btn-primary"
                  disabled={busy || !confirmed || typed.trim().toUpperCase() !== "SUBMIT"}
                  onClick={submitBrowser}
                >
                  Submit application
                </button>
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}

