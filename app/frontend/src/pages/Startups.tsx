import { useState } from "react";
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
import type { FundingSignal, WatchlistEntry } from "../types";

export default function Startups() {
  const [days, setDays] = useState(45);
  const [round, setRound] = useState("");
  const [busy, setBusy] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [watchForm, setWatchForm] = useState({
    company: "",
    ats_type: "greenhouse",
    ats_slug: "",
    domain: "",
  });

  const signalsLoad = useLoad(
    () =>
      api.get<FundingSignal[]>(
        `/api/startups?days=${days}${round ? `&round=${encodeURIComponent(round)}` : ""}`
      ),
    [days, round]
  );
  const watchlistLoad = useLoad(() => api.get<WatchlistEntry[]>("/api/startups/watchlist"), []);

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
      setBusyId(null);
    }
  }

  async function refresh() {
    await run(async () => {
      const result = await api.post<{
        found: number;
        new: number;
        errors: string[];
        message: string;
      }>("/api/startups/refresh", { days });
      signalsLoad.reload();
      setMessage(
        result.message + (result.errors.length ? ` ${result.errors.join(" ")}` : "")
      );
    });
  }

  async function importJobs(signal: FundingSignal) {
    setBusyId(signal.id);
    await run(async () => {
      const result = await api.post<{
        company: string;
        ats_type: string | null;
        ats_slug: string | null;
        imported: number;
        duplicates: number;
        error: string | null;
      }>(`/api/startups/${signal.id}/import`);
      signalsLoad.reload();
      watchlistLoad.reload();
      setMessage(
        result.error
          ? `${result.company}: ${result.error}`
          : `${result.company}: imported ${result.imported} job(s) from ${result.ats_type}:${result.ats_slug} (${result.duplicates} duplicates).`
      );
    });
  }

  async function addWatchlist() {
    await run(async () => {
      await api.post("/api/startups/watchlist", {
        company: watchForm.company,
        ats_type: watchForm.ats_type,
        ats_slug: watchForm.ats_slug || null,
        domain: watchForm.domain || null,
      });
      watchlistLoad.reload();
      setWatchForm({ ...watchForm, company: "", ats_slug: "", domain: "" });
      setMessage("Company added to the watchlist.");
    });
  }

  async function removeWatchlist(entry: WatchlistEntry) {
    if (!window.confirm(`Stop watching ${entry.company}?`)) return;
    await run(async () => {
      await api.del(`/api/startups/watchlist/${entry.id}`);
      watchlistLoad.reload();
      setMessage("Watchlist entry removed.");
    });
  }

  return (
    <div>
      <PageHeader
        title="Recently funded startups"
        subtitle="Best-effort funding radar from public TechCrunch and Hacker News stories, then public ATS boards for actual openings."
        actions={
          <button className="btn btn-primary" onClick={refresh} disabled={busy}>
            {busy ? "Scanning…" : "Refresh funding news"}
          </button>
        }
      />
      <ErrorBox error={error || signalsLoad.error} />
      {message && <Notice>{message}</Notice>}

      <div className="notice">
        Funding signals are derived heuristically from headlines and may be incomplete. “Watch +
        import jobs” tries public Greenhouse, Lever and Ashby boards; when no board is found, add
        the company’s ATS slug manually below. This targets startups that just raised, which can
        have faster hiring loops than large companies.
      </div>

      <Card
        title={`Funding signals (${signalsLoad.data?.length ?? 0})`}
        actions={
          <div className="row gap wrap">
            <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
              <option value={30}>Last 30 days</option>
              <option value={45}>Last 45 days</option>
              <option value={90}>Last 90 days</option>
              <option value={180}>Last 180 days</option>
            </select>
            <select value={round} onChange={(event) => setRound(event.target.value)}>
              <option value="">All rounds</option>
              <option value="pre-seed">Pre-seed</option>
              <option value="seed">Seed</option>
              <option value="series a">Series A</option>
              <option value="series b">Series B</option>
            </select>
          </div>
        }
      >
        {signalsLoad.loading && !signalsLoad.data ? (
          <Spinner />
        ) : !signalsLoad.data?.length ? (
          <Empty title="No funding signals yet">
            Click “Refresh funding news” to scan public sources.
          </Empty>
        ) : (
          <div className="list">
            {signalsLoad.data.map((signal) => (
              <div className="list-item" key={signal.id}>
                <div>
                  <div className="row gap wrap">
                    <strong>{signal.company}</strong>
                    <Badge tone="info">{signal.round}</Badge>
                    <Badge tone="neutral">{signal.amount}</Badge>
                    {signal.watched && <Badge tone="good">watched</Badge>}
                  </div>
                  <div className="muted small">
                    {signal.announced_date ?? "date unknown"} · {signal.source} ·{" "}
                    {formatDate(signal.created_at)}
                  </div>
                  <div className="small">{signal.summary}</div>
                  <a href={signal.url} target="_blank" rel="noreferrer" className="small">
                    Source article
                  </a>
                </div>
                <div className="col" style={{ minWidth: 150 }}>
                  <button
                    className="btn btn-small btn-primary"
                    onClick={() => importJobs(signal)}
                    disabled={busy}
                  >
                    {busyId === signal.id ? "Importing…" : "Watch + import jobs"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <div className="split">
        <Card title={`Watchlist (${watchlistLoad.data?.length ?? 0})`}>
          {!watchlistLoad.data?.length ? (
            <Empty title="No watched companies" />
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Company</th>
                  <th>ATS</th>
                  <th>Added</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {watchlistLoad.data.map((entry) => (
                  <tr key={entry.id}>
                    <td>
                      <strong>{entry.company}</strong>
                      <div className="muted small">{entry.domain}</div>
                    </td>
                    <td className="small">
                      {entry.ats_type ? `${entry.ats_type}:${entry.ats_slug}` : "not resolved"}
                    </td>
                    <td className="muted small">{formatDate(entry.created_at)}</td>
                    <td>
                      <button
                        className="btn btn-small btn-danger"
                        onClick={() => removeWatchlist(entry)}
                        disabled={busy}
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card title="Add a company manually">
          <Field label="Company">
            <input
              value={watchForm.company}
              onChange={(event) => setWatchForm({ ...watchForm, company: event.target.value })}
              placeholder="Acme Robotics"
            />
          </Field>
          <Field label="ATS type">
            <select
              value={watchForm.ats_type}
              onChange={(event) => setWatchForm({ ...watchForm, ats_type: event.target.value })}
            >
              <option value="greenhouse">Greenhouse</option>
              <option value="lever">Lever</option>
              <option value="ashby">Ashby</option>
            </select>
          </Field>
          <Field label="ATS slug" hint="The company slug in the board URL, e.g. acme.">
            <input
              value={watchForm.ats_slug}
              onChange={(event) => setWatchForm({ ...watchForm, ats_slug: event.target.value })}
              placeholder="acme"
            />
          </Field>
          <Field label="Domain">
            <input
              value={watchForm.domain}
              onChange={(event) => setWatchForm({ ...watchForm, domain: event.target.value })}
              placeholder="acme.com"
            />
          </Field>
          <button
            className="btn btn-primary"
            onClick={addWatchlist}
            disabled={busy || !watchForm.company.trim()}
          >
            Add to watchlist
          </button>
          <p className="help" style={{ marginTop: 8 }}>
            Watched companies are included when a saved search uses the “Startup watchlist (ATS)”
            source.
          </p>
        </Card>
      </div>
    </div>
  );
}
