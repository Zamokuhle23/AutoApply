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
  statusTone,
  useLoad,
} from "../components/ui";
import type { AutonomySettings, AutonomyStatus, Job } from "../types";

const OPTIONS: Array<{
  key: keyof AutonomySettings;
  label: string;
  hint: string;
  dangerous?: boolean;
}> = [
  {
    key: "auto_fill_applications",
    label: "Auto-fill application forms",
    hint: "Fill reliable, verified fields in the controlled browser.",
  },
  {
    key: "auto_attach_approved_documents",
    label: "Attach approved documents",
    hint: "Upload only the approved CV and cover letter.",
  },
  {
    key: "auto_submit_applications",
    label: "Auto-submit applications after safety checks",
    hint: "Only when every required field is verified, no unknown information remains, no CAPTCHA/auth is present, and no legal declaration is required.",
    dangerous: true,
  },
  {
    key: "auto_accept_legal_declarations",
    label: "Auto-accept legal declarations",
    hint: "Recorded preference only. Personal attestations, consent, certifications and background-check authorizations always pause for you.",
    dangerous: true,
  },
  {
    key: "stop_on_captcha",
    label: "Stop the batch on CAPTCHA / MFA",
    hint: "If off, the app skips that application and continues. It never solves or bypasses the challenge.",
  },
  {
    key: "require_review_for_unknown_fields",
    label: "Require review for unknown fields",
    hint: "If off, optional unknown fields may be left blank; required unknown fields always block submission.",
  },
];

export default function Autonomy() {
  const statusLoad = useLoad(() => api.get<AutonomyStatus>("/api/autonomy"), []);
  const jobsLoad = useLoad(() => api.get<{ items: Job[] }>("/api/jobs?status=ready_to_apply&limit=50"), []);
  const queueLoad = useLoad(
    () =>
      api.get<
        Array<{
          session_id: string;
          job_id: number;
          job_title: string;
          company: string;
          application_url: string;
          paused_reason: string;
          filled: Array<Record<string, any>>;
          skipped: Array<Record<string, any>>;
        }>
      >("/api/autonomy/queue"),
    []
  );
  const [form, setForm] = useState<AutonomySettings | null>(null);
  const [limit, setLimit] = useState(1);
  const [jobId, setJobId] = useState("");
  const [headed, setHeaded] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [result, setResult] = useState<AutonomyStatus["last_result"] | null>(null);

  useEffect(() => {
    if (statusLoad.data) setForm(JSON.parse(JSON.stringify(statusLoad.data.settings)));
  }, [statusLoad.data]);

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

  async function save() {
    if (!form) return;
    await run(async () => {
      const updated = await api.put<AutonomyStatus>("/api/autonomy", form);
      statusLoad.setData(updated);
      setForm(JSON.parse(JSON.stringify(updated.settings)));
      setMessage("Autonomy settings saved.");
    });
  }

  async function resume(sessionId: string) {
    await run(async () => {
      const response = await api.post<Record<string, any>>(
        `/api/autonomy/resume/${sessionId}`
      );
      statusLoad.reload();
      jobsLoad.reload();
      queueLoad.reload();
      setMessage(
        response.message ||
          (response.status === "submitted"
            ? "Resumed and submitted successfully."
            : String(response.status))
      );
    });
  }

  async function start() {
    await run(async () => {
      const params = new URLSearchParams({
        limit: String(jobId ? 1 : limit),
        headed: String(headed),
      });
      if (jobId) params.set("job_id", jobId);
      const response = await api.post<AutonomyStatus["last_result"]>(
        `/api/autonomy/run?${params.toString()}`
      );
      setResult(response);
      statusLoad.reload();
      jobsLoad.reload();
      queueLoad.reload();
      setMessage(
        `Autonomy: ${response?.submitted ?? 0} submitted, ${response?.paused ?? 0} paused, ` +
          `${response?.skipped ?? 0} skipped.`
      );
    });
  }

  if (statusLoad.loading && !statusLoad.data) return <Spinner />;
  if (!form) {
    return (
      <div>
        <ErrorBox error={statusLoad.error} />
        <Empty title="Autonomy settings unavailable">Reload the page.</Empty>
      </div>
    );
  }

  const shown = result ?? statusLoad.data?.last_result ?? null;

  return (
    <div>
      <PageHeader
        title="Autonomy"
        subtitle="Choose how far the app may go automatically. External, irreversible actions stay off by default."
        actions={
          <Link className="btn" to="/logs">
            Audit logs
          </Link>
        }
      />
      <ErrorBox error={error || statusLoad.error} />
      {message && <Notice>{message}</Notice>}

      <div className="grid kpi">
        <div className="kpi-card">
          <div className="value">{statusLoad.data?.ready_to_apply ?? 0}</div>
          <div className="label">Ready to apply</div>
        </div>
        <div className="kpi-card">
          <div className="value">{statusLoad.data?.submitted ?? 0}</div>
          <div className="label">Submitted</div>
        </div>
        <div className="kpi-card">
          <div className="value">{statusLoad.data?.needs_human ?? 0}</div>
          <div className="label">Needs you</div>
        </div>
      </div>

      <div className="split" style={{ marginTop: 18 }}>
        <Card title="Automation settings">
          {OPTIONS.map((option) => (
            <div key={option.key} style={{ marginBottom: 14 }}>
              <label className="checkbox-line" style={{ marginBottom: 2 }}>
                <input
                  type="checkbox"
                  checked={Boolean(form[option.key])}
                  onChange={(event) => setForm({ ...form, [option.key]: event.target.checked })}
                />
                <span>
                  <strong>{option.label}</strong>
                  {option.dangerous && (
                    <>
                      {" "}
                      <Badge tone="warn">irreversible</Badge>
                    </>
                  )}
                </span>
              </label>
              <div className="help" style={{ marginLeft: 24 }}>
                {option.hint}
              </div>
            </div>
          ))}
          <button className="btn btn-primary" onClick={save} disabled={busy}>
            Save settings
          </button>
          <p className="help" style={{ marginTop: 10 }}>
            Hard stops that are never automated: CAPTCHA/MFA, personal attestations/legal consent,
            background checks, certifications, unknown required fields, and submission without an
            observed success state.
          </p>
        </Card>

        <div>
          <Card title="Run autonomy">
            <Field label="Application">
              <select value={jobId} onChange={(event) => setJobId(event.target.value)}>
                <option value="">Next ready applications (up to limit)</option>
                {(jobsLoad.data?.items ?? []).map((job) => (
                  <option key={job.id} value={job.id}>
                    {job.title} · {job.company}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Batch limit">
              <input
                type="number"
                min={1}
                max={10}
                value={limit}
                onChange={(event) => setLimit(Number(event.target.value))}
                disabled={Boolean(jobId)}
              />
            </Field>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={headed}
                onChange={(event) => setHeaded(event.target.checked)}
              />
              Show the browser (required if you may need to solve CAPTCHA or review)
            </label>
            <button className="btn btn-primary" onClick={start} disabled={busy}>
              {busy ? "Working…" : "Run autonomy now"}
            </button>
            <p className="help" style={{ marginTop: 8 }}>
              The run fills and, if enabled and safe, submits. It stops on CAPTCHA, legal terms,
              required unknown fields, or an unverified submit.
            </p>
          </Card>

          <Card title={`CAPTCHA queue (${queueLoad.data?.length ?? 0})`}>
            {!queueLoad.data?.length ? (
              <Empty title="No pending CAPTCHA sessions">
                Skipped CAPTCHA applications stay open here for you to solve and resume.
              </Empty>
            ) : (
              <div className="col">
                {queueLoad.data.map((item) => (
                  <div className="list-item" key={item.session_id}>
                    <div>
                      <strong>{item.job_title || `Job #${item.job_id}`}</strong>
                      <div className="muted small">{item.company}</div>
                      <div className="small">{item.paused_reason}</div>
                      <div className="help">
                        Filled so far: {item.filled?.length ?? 0} · skipped:{" "}
                        {item.skipped?.length ?? 0}
                      </div>
                    </div>
                    <div className="col" style={{ minWidth: 120 }}>
                      <button
                        className="btn btn-small btn-primary"
                        onClick={() => resume(item.session_id)}
                        disabled={busy}
                      >
                        Resume
                      </button>
                      <a
                        className="btn btn-small"
                        href={`/api/browser/sessions/${item.session_id}/screenshot`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Screenshot
                      </a>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <p className="help" style={{ marginTop: 8 }}>
              Solve the CAPTCHA in the open browser, then click Resume. Fields are filled after
              verification; the queue is lost if the server restarts.
            </p>
          </Card>

          <Card title="Last run">
            {!shown?.ran_at ? (
              <Empty title="No autonomy run yet" />
            ) : (
              <div className="col">
                <div className="muted small">
                  {formatDate(shown.ran_at)} · {shown.submitted ?? 0} submitted ·{" "}
                  {shown.paused ?? 0} paused · {shown.skipped ?? 0} skipped
                </div>
                {(shown.results ?? []).map((item) => (
                  <div className="list-item" key={`${item.job_id}-${item.status}`}>
                    <div>
                      <div className="row gap wrap">
                        <strong>{item.title || `Job #${item.job_id}`}</strong>
                        <Badge tone={statusTone(item.status)}>{item.status}</Badge>
                      </div>
                      <div className="small">{item.message}</div>
                      {item.unknown_required?.length ? (
                        <div className="help">
                          Unknown required: {item.unknown_required.join(", ")}
                        </div>
                      ) : null}
                      {item.legal_blockers?.length ? (
                        <div className="help">
                          Legal blockers: {item.legal_blockers.join(", ")}
                        </div>
                      ) : null}
                    </div>
                    <div className="col" style={{ minWidth: 120 }}>
                      {(["paused", "needs_human", "captcha_pending"] as string[]).includes(
                        item.status
                      ) &&
                        item.session_id && (
                          <button
                            className="btn btn-small btn-primary"
                            onClick={() => resume(item.session_id!)}
                            disabled={busy}
                          >
                            Resume after CAPTCHA
                          </button>
                        )}
                      {item.session_id && (
                        <a
                          className="btn btn-small"
                          href={`/api/browser/sessions/${item.session_id}/screenshot`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Screenshot
                        </a>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
