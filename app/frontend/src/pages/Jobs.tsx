import { FormEvent, useState } from "react";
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
  Score,
  Spinner,
  statusTone,
  useLoad,
} from "../components/ui";
import type { Job } from "../types";

const STATUSES = [
  "discovered",
  "analyzed",
  "shortlisted",
  "rejected_by_user",
  "preparing_documents",
  "awaiting_review",
  "ready_to_apply",
  "application_started",
  "submitted",
  "assessment",
  "interview",
  "offer",
  "rejected_by_employer",
  "withdrawn",
  "closed",
];

const EMPTY_FORM = {
  title: "",
  company: "",
  location: "",
  work_mode: "unknown",
  employment_type: "",
  application_url: "",
  description: "",
};

export default function Jobs() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [minScore, setMinScore] = useState("");
  const [startup, setStartup] = useState("");
  const [applicationRoute, setApplicationRoute] = useState("");
  const [eligibility, setEligibility] = useState("");
  const [sort, setSort] = useState("title_match");
  const query = new URLSearchParams();
  if (search) query.set("search", search);
  if (status) query.set("status", status);
  if (minScore) query.set("min_score", minScore);
  if (startup) query.set("startup", startup);
  if (applicationRoute) query.set("application_route", applicationRoute);
  if (eligibility) query.set("global_remote_eligibility", eligibility);
  query.set("sort", sort);

  const { data, error, loading, reload } = useLoad(
    () => api.get<{ items: Job[]; total: number }>(`/api/jobs?${query.toString()}`),
    [search, status, minScore, startup, applicationRoute, eligibility, sort]
  );
  const exclusionsLoad = useLoad(
    () => api.get<{ companies: string[] }>("/api/jobs/excluded-companies"),
    []
  );
  const [excludeInput, setExcludeInput] = useState("");

  const [tab, setTab] = useState<"url" | "manual" | "file">("url");
  const [url, setUrl] = useState("");
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [addError, setAddError] = useState<unknown>(null);
  const [file, setFile] = useState<File | null>(null);

  async function addUrl(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setAddError(null);
    setMessage(null);
    try {
      const job = await api.post<Job>("/api/jobs/import-url?parse=true", { url });
      setMessage(`Imported "${job.title}" (${job.company}) from the page.`);
      setUrl("");
      reload();
    } catch (err) {
      setAddError(err);
    } finally {
      setBusy(false);
    }
  }

  async function addManual(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setAddError(null);
    setMessage(null);
    try {
      const job = await api.post<Job>("/api/jobs?parse=true", form);
      setMessage(`Added "${job.title || job.company}". Requirements extracted.`);
      setForm(EMPTY_FORM);
      reload();
    } catch (err) {
      setAddError(err);
    } finally {
      setBusy(false);
    }
  }

  async function importFile(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    setAddError(null);
    setMessage(null);
    try {
      const result = await api.upload<{ imported: number; duplicates: number; errors: string[] }>(
        "/api/jobs/import",
        file
      );
      setMessage(
        `Imported ${result.imported} job(s); ${result.duplicates} duplicate(s) skipped.` +
          (result.errors.length ? ` ${result.errors.length} error(s).` : "")
      );
      setFile(null);
      reload();
    } catch (err) {
      setAddError(err);
    } finally {
      setBusy(false);
    }
  }

  async function excludeCompany(companyName: string) {
    const company = companyName.trim();
    if (!company) return;
    setAddError(null);
    try {
      await api.post("/api/jobs/excluded-companies", { company });
      setExcludeInput("");
      exclusionsLoad.reload();
      reload();
      setMessage(`Excluded ${company} from the jobs list. It is saved and can be restored below.`);
    } catch (err) {
      setAddError(err);
    }
  }

  async function restoreCompany(companyName: string) {
    setAddError(null);
    try {
      await api.del(
        `/api/jobs/excluded-companies?company=${encodeURIComponent(companyName)}`
      );
      exclusionsLoad.reload();
      reload();
      setMessage(`Restored ${companyName}; its jobs will appear again if they match the filters.`);
    } catch (err) {
      setAddError(err);
    }
  }

  async function addExclusion(event: FormEvent) {
    event.preventDefault();
    await excludeCompany(excludeInput);
  }

  async function analyzeAll() {
    setBusy(true);
    setAddError(null);
    try {
      const result = await api.post<{ analyzed: number }>("/api/matching/analyze-all?use_ai=false");
      setMessage(`Analyzed ${result.analyzed} job(s) with deterministic evidence scoring.`);
      reload();
    } catch (err) {
      setAddError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="Jobs"
        subtitle="Import listings, extract requirements and score fit against your verified profile."
        actions={
          <button className="btn" onClick={analyzeAll} disabled={busy}>
            Analyze all
          </button>
        }
      />

      <Card title="Add a job">
        <div className="row gap" style={{ marginBottom: 14 }}>
          <button
            className={`btn btn-small ${tab === "url" ? "btn-primary" : ""}`}
            onClick={() => setTab("url")}
          >
            From URL
          </button>
          <button
            className={`btn btn-small ${tab === "manual" ? "btn-primary" : ""}`}
            onClick={() => setTab("manual")}
          >
            Manually
          </button>
          <button
            className={`btn btn-small ${tab === "file" ? "btn-primary" : ""}`}
            onClick={() => setTab("file")}
          >
            CSV / JSON
          </button>
        </div>
        <ErrorBox error={addError} />
        {message && <Notice>{message}</Notice>}

        {tab === "url" && (
          <form onSubmit={addUrl} className="inline-form">
            <Field label="Job posting URL" hint="The page is fetched once, respectfully.">
              <input
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder="https://company.example/careers/role"
                required
              />
            </Field>
            <button className="btn btn-primary" disabled={busy}>
              {busy ? "Importing…" : "Import & parse"}
            </button>
          </form>
        )}

        {tab === "manual" && (
          <form onSubmit={addManual}>
            <div className="form-grid">
              <Field label="Title">
                <input
                  value={form.title}
                  onChange={(event) => setForm({ ...form, title: event.target.value })}
                  required
                />
              </Field>
              <Field label="Company">
                <input
                  value={form.company}
                  onChange={(event) => setForm({ ...form, company: event.target.value })}
                />
              </Field>
              <Field label="Location">
                <input
                  value={form.location}
                  onChange={(event) => setForm({ ...form, location: event.target.value })}
                />
              </Field>
              <Field label="Work mode">
                <select
                  value={form.work_mode}
                  onChange={(event) => setForm({ ...form, work_mode: event.target.value })}
                >
                  <option value="unknown">Unknown</option>
                  <option value="remote">Remote</option>
                  <option value="hybrid">Hybrid</option>
                  <option value="on-site">On-site</option>
                </select>
              </Field>
              <Field label="Application URL">
                <input
                  value={form.application_url}
                  onChange={(event) => setForm({ ...form, application_url: event.target.value })}
                  placeholder="https://…"
                />
              </Field>
              <Field label="Employment type">
                <input
                  value={form.employment_type}
                  onChange={(event) => setForm({ ...form, employment_type: event.target.value })}
                  placeholder="Full-time"
                />
              </Field>
            </div>
            <Field label="Job description" hint="Paste the full description for better extraction.">
              <textarea
                rows={8}
                value={form.description}
                onChange={(event) => setForm({ ...form, description: event.target.value })}
                required
              />
            </Field>
            <button className="btn btn-primary" disabled={busy}>
              {busy ? "Saving…" : "Add & extract requirements"}
            </button>
          </form>
        )}

        {tab === "file" && (
          <form onSubmit={importFile} className="col">
            <label className="dropzone">
              <input
                type="file"
                accept=".json,.csv"
                hidden
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
              {file ? file.name : "Choose a JSON or CSV file of jobs"}
            </label>
            <div>
              <button className="btn btn-primary" disabled={!file || busy}>
                {busy ? "Importing…" : "Import jobs"}
              </button>
            </div>
          </form>
        )}
      </Card>

      <Card title={`Excluded companies${exclusionsLoad.data?.companies?.length ? ` (${exclusionsLoad.data.companies.length})` : ""}`}>
        <p className="help">
          Excluding a company is saved and filters it from this list without deleting its jobs.
          Remove an exclusion to make its jobs appear again.
        </p>
        <div className="row gap wrap" style={{ marginBottom: 10 }}>
          {(exclusionsLoad.data?.companies ?? []).map((company) => (
            <span key={company} className="badge" style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
              {company}
              <button
                className="btn btn-small"
                style={{ padding: "0 6px" }}
                onClick={() => restoreCompany(company)}
                title={`Restore ${company}`}
              >
                x
              </button>
            </span>
          ))}
          {!(exclusionsLoad.data?.companies ?? []).length && (
            <span className="muted small">No companies excluded.</span>
          )}
        </div>
        <form onSubmit={addExclusion} className="inline-form">
          <input
            value={excludeInput}
            onChange={(event) => setExcludeInput(event.target.value)}
            placeholder="Company name to exclude"
          />
          <button className="btn" disabled={!excludeInput.trim()}>
            Exclude company
          </button>
        </form>
      </Card>

      <Card
        title={data ? `${data.total} job(s)` : "Jobs"}
        actions={
          <div className="row gap wrap">
            <select value={sort} onChange={(event) => setSort(event.target.value)}>
              <option value="title_match">Target title match</option>
              <option value="fit">Fit score</option>
              <option value="newest">Newest first</option>
            </select>
            <input
              style={{ width: 220 }}
              placeholder="Search title, company…"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            <select value={status} onChange={(event) => setStatus(event.target.value)}>
              <option value="">All statuses</option>
              {STATUSES.map((value) => (
                <option key={value} value={value}>
                  {value.replaceAll("_", " ")}
                </option>
              ))}
            </select>
            <select value={minScore} onChange={(event) => setMinScore(event.target.value)}>
              <option value="">Any score</option>
              <option value="50">50+</option>
              <option value="75">75+</option>
            </select>
            <select value={startup} onChange={(event) => setStartup(event.target.value)}>
              <option value="">All companies</option>
              <option value="true">Recently funded startups</option>
              <option value="false">Established companies</option>
            </select>
            <select
              value={applicationRoute}
              onChange={(event) => setApplicationRoute(event.target.value)}
            >
              <option value="">Any apply route</option>
              <option value="QUICK_APPLY">Quick apply</option>
              <option value="APPLY_EXTERNALLY">Apply externally</option>
              <option value="UNKNOWN">Unknown route</option>
            </select>
            <select value={eligibility} onChange={(event) => setEligibility(event.target.value)}>
              <option value="">Any eligibility</option>
              <option value="worldwide">Worldwide remote</option>
              <option value="regional">Regional only</option>
              <option value="country_specific">Country-specific</option>
              <option value="not_remote">Not remote</option>
              <option value="unknown">Eligibility unknown</option>
            </select>
          </div>
        }
      >
        <ErrorBox error={error || exclusionsLoad.error} />
        {loading && !data ? (
          <Spinner />
        ) : !data?.items?.length ? (
          <Empty title="No jobs match">
            Import a posting above, or relax the filters.
          </Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Role</th>
                <th>Location</th>
                <th>Score</th>
                <th>Route</th>
                <th>Eligibility</th>
                <th>Status</th>
                <th>Docs</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((job) => (
                <tr key={job.id} className="clickable">
                  <td>
                    <Link to={`/jobs/${job.id}`} className="title">
                      {job.title || "(untitled)"}
                    </Link>
                    <div className="muted small row gap wrap">
                      <span>{job.company}</span>
                      <button
                        className="btn btn-small"
                        onClick={(event) => {
                          event.preventDefault();
                          event.stopPropagation();
                          excludeCompany(job.company);
                        }}
                      >
                        Exclude
                      </button>
                      <span>· {job.source}</span>
                      {job.startup && (
                        <Badge tone="info">{job.funding_round || "recently funded"} startup</Badge>
                      )}
                    </div>
                  </td>
                  <td className="small">
                    {job.location || "—"}
                    <div className="muted">{job.work_mode}</div>
                  </td>
                  <td>
                    <Score value={job.fit_score} />
                  </td>
                  <td>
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
                    <div className="muted small">{job.application_provider}</div>
                  </td>
                  <td>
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
                  </td>
                  <td>
                    <Badge tone={statusTone(job.status)}>{job.status.replaceAll("_", " ")}</Badge>
                  </td>
                  <td className="small">{job.document_count}</td>
                  <td className="muted small">
                    {job.updated_at ? new Date(job.updated_at).toLocaleDateString() : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
