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
import type { Application } from "../types";

const STATUSES = [
  "application_started",
  "submitted",
  "assessment",
  "interview",
  "offer",
  "rejected_by_employer",
  "withdrawn",
  "closed",
];

export default function Applications() {
  const { data, error, loading, reload } = useLoad(
    () => api.get<Application[]>("/api/applications"),
    []
  );
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const [notes, setNotes] = useState("");
  const [nextAction, setNextAction] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  const selected = data?.find((app) => app.id === selectedId) ?? null;

  useEffect(() => {
    if (selected) {
      setStatus(selected.status);
      setNotes(selected.notes);
      setNextAction(selected.next_action);
    }
  }, [selectedId, selected?.id]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      await action();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!selected) return;
    await run(async () => {
      const payload: Record<string, unknown> = { notes, next_action: nextAction };
      if (status !== selected.status) payload.status = status;
      await api.patch(`/api/applications/${selected.id}`, payload);
      reload();
      setMessage("Application updated.");
    });
  }

  async function markSubmitted() {
    if (!selected) return;
    const typed = window.prompt(
      "Only use this if YOU submitted the application yourself.\n\nType SUBMIT to confirm:"
    );
    if (typed === null) return;
    if (typed.trim().toUpperCase() !== "SUBMIT") {
      setActionError("Confirmation text did not match SUBMIT. Nothing was changed.");
      return;
    }
    await run(async () => {
      await api.post(`/api/applications/${selected.id}/mark-submitted`, {
        confirm: true,
        typed_confirmation: typed,
      });
      reload();
      setMessage("Marked as submitted based on your explicit confirmation.");
    });
  }

  async function remove() {
    if (!selected) return;
    if (!window.confirm("Delete this application record? Job and documents remain.")) return;
    await run(async () => {
      await api.del(`/api/applications/${selected.id}?confirm=DELETE`);
      setSelectedId(null);
      reload();
      setMessage("Application record deleted.");
    });
  }

  return (
    <div>
      <PageHeader
        title="Application tracker"
        subtitle="Every status change is timestamped. The app never claims a submission you did not confirm."
      />
      <ErrorBox error={actionError || error} />
      {message && <Notice>{message}</Notice>}

      <div className="split">
        <Card title={`Applications (${data?.length ?? 0})`}>
          {loading && !data ? (
            <Spinner />
          ) : !data?.length ? (
            <Empty title="No applications yet">
              Open a job and use the browser assistant, or create a record from the job page.
            </Empty>
          ) : (
            <div className="list">
              {data.map((app) => (
                <button
                  key={app.id}
                  className="list-item"
                  style={{
                    textAlign: "left",
                    cursor: "pointer",
                    background: selectedId === app.id ? "#f6f7ff" : "white",
                    borderColor: selectedId === app.id ? "#b9bdf5" : undefined,
                  }}
                  onClick={() => setSelectedId(app.id)}
                >
                  <div>
                    <div className="row gap wrap">
                      <strong>{app.job_title || `Job #${app.job_id}`}</strong>
                      <Badge tone={statusTone(app.status)}>{app.status.replaceAll("_", " ")}</Badge>
                    </div>
                    <div className="muted small">{app.company}</div>
                    <div className="muted small">
                      Updated {formatDate(app.updated_at)}
                      {app.applied_at ? ` · applied ${formatDate(app.applied_at)}` : ""}
                    </div>
                  </div>
                  <div className="small muted">{app.document_labels.length} document(s)</div>
                </button>
              ))}
            </div>
          )}
        </Card>

        <div>
          {!selected ? (
            <Card>
              <Empty title="Select an application">Review status, documents and notes.</Empty>
            </Card>
          ) : (
            <Card
              title={
                <span className="row gap wrap">
                  {selected.job_title}
                  <Badge tone={statusTone(selected.status)}>
                    {selected.status.replaceAll("_", " ")}
                  </Badge>
                </span>
              }
              actions={<Link className="btn btn-small" to={`/jobs/${selected.job_id}`}>Job</Link>}
            >
              <Field label="Status">
                <select value={status} onChange={(event) => setStatus(event.target.value)}>
                  {STATUSES.map((value) => (
                    <option key={value} value={value}>
                      {value.replaceAll("_", " ")}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Next action">
                <input value={nextAction} onChange={(event) => setNextAction(event.target.value)} />
              </Field>
              <Field label="Notes">
                <textarea rows={4} value={notes} onChange={(event) => setNotes(event.target.value)} />
              </Field>
              <div className="row gap wrap">
                <button className="btn btn-primary" onClick={save} disabled={busy}>
                  Save
                </button>
                <button className="btn" onClick={markSubmitted} disabled={busy}>
                  I submitted this myself
                </button>
                <button className="btn btn-danger" onClick={remove} disabled={busy}>
                  Delete record
                </button>
              </div>

              <div className="divider" />
              <h3>Documents</h3>
              {selected.document_labels.length ? (
                <ul className="small" style={{ paddingLeft: 18 }}>
                  {selected.document_labels.map((label, index) => (
                    <li key={index}>{label}</li>
                  ))}
                </ul>
              ) : (
                <p className="muted small">
                  No approved documents attached. Approve documents in the job page first.
                </p>
              )}

              <div className="divider" />
              <h3>Status history</h3>
              {selected.events.map((event) => (
                <div className="activity-row" key={event.id}>
                  <span className="dot" />
                  <div>
                    <strong>{event.status.replaceAll("_", " ")}</strong>
                    <div className="muted small">{event.note || "—"}</div>
                    <div className="muted small">{formatDate(event.created_at)}</div>
                  </div>
                </div>
              ))}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
