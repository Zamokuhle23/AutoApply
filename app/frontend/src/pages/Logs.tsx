import { useState } from "react";
import { api } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Notice,
  PageHeader,
  Spinner,
  formatDate,
  useLoad,
} from "../components/ui";
import type { LogEntry } from "../types";

export default function Logs() {
  const [level, setLevel] = useState("");
  const { data, error, loading, reload } = useLoad(
    () => api.get<LogEntry[]>(`/api/logs?limit=250${level ? `&level=${level}` : ""}`),
    [level]
  );
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);

  async function deleteAll() {
    const typed = window.prompt(
      "This removes your profile, jobs, documents, applications and activity from the local database.\n" +
        "Provider configurations and API keys are kept unless you delete them separately.\n\n" +
        'Type DELETE to confirm:'
    );
    if (typed === null) return;
    if (typed !== "DELETE") {
      setActionError('Confirmation text did not match "DELETE".');
      return;
    }
    setActionError(null);
    try {
      await api.del("/api/data?confirm=DELETE&include_providers=false");
      setMessage("Local candidate data deleted.");
      reload();
    } catch (err) {
      setActionError(err);
    }
  }

  return (
    <div>
      <PageHeader
        title="System & logs"
        subtitle="Operational metadata only. Prompts and profile contents are never written to logs, and secrets are redacted."
        actions={
          <>
            <a className="btn" href="/api/export">
              Export all data
            </a>
            <button className="btn btn-danger" onClick={deleteAll}>
              Delete local data
            </button>
          </>
        }
      />
      <ErrorBox error={actionError || error} />
      {message && <Notice>{message}</Notice>}

      <Card title="Privacy & safety">
        <div className="grid two">
          <div>
            <h3>What stays local</h3>
            <ul className="small" style={{ paddingLeft: 18 }}>
              <li>SQLite database, generated documents and screenshots under <code>data/</code>.</li>
              <li>API keys in the OS keyring (or a user-only gitignored file).</li>
              <li>Browser sessions in a persistent Playwright profile.</li>
            </ul>
          </div>
          <div>
            <h3>Hard limits</h3>
            <ul className="small" style={{ paddingLeft: 18 }}>
              <li>No application is submitted without explicit confirmation.</li>
              <li>CAPTCHA, MFA and legal declarations are never filled or bypassed.</li>
              <li>Job descriptions are treated as untrusted data against prompt injection.</li>
              <li>Remote AI calls are visible and can be disabled with local-only mode.</li>
            </ul>
          </div>
        </div>
      </Card>

      <Card
        title="Activity log"
        actions={
          <select value={level} onChange={(event) => setLevel(event.target.value)}>
            <option value="">All levels</option>
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="error">Error</option>
          </select>
        }
      >
        {loading && !data ? (
          <Spinner />
        ) : !data?.length ? (
          <Empty title="No log entries" />
        ) : (
          <div>
            {data.map((entry) => (
              <div className={`activity-row ${entry.level}`} key={entry.id}>
                <span className="dot" />
                <div className="grow">
                  <div className="row gap wrap">
                    <strong>{entry.event.replaceAll("_", " ")}</strong>
                    <Badge
                      tone={
                        entry.level === "error" ? "bad" : entry.level === "warning" ? "warn" : "neutral"
                      }
                    >
                      {entry.level}
                    </Badge>
                    <span className="muted small">{formatDate(entry.created_at)}</span>
                  </div>
                  <div className="small">{entry.message}</div>
                  {entry.meta && Object.keys(entry.meta).length > 0 && (
                    <div className="muted small mono">{JSON.stringify(entry.meta)}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card title="API docs">
        <p className="small">
          The OpenAPI schema is available at <a href="/docs">/docs</a>. All endpoints are bound to
          127.0.0.1 by default.
        </p>
      </Card>
    </div>
  );
}
