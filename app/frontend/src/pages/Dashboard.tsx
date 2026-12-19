import { Link } from "react-router-dom";
import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Score, Spinner, formatDate, useLoad } from "../components/ui";
import type { DashboardData } from "../types";

const KPI: Array<[keyof DashboardData["counts"], string]> = [
  ["jobs_discovered", "Jobs discovered"],
  ["jobs_analyzed", "Analyzed"],
  ["shortlisted", "Shortlisted"],
  ["drafts_awaiting_review", "Drafts to review"],
  ["applications_in_progress", "In progress"],
  ["applications_submitted", "Submitted"],
  ["interviews", "Interviews"],
  ["offers", "Offers"],
];

export default function Dashboard() {
  const { data, error, loading, reload } = useLoad(() => api.get<DashboardData>("/api/dashboard"), []);

  const lastTest = ((data?.provider_status?.last_test as Record<string, unknown>) ?? {}) as Record<string, unknown>;

  if (loading && !data) return <Spinner />;
  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Dashboard</h1>
          <p className="muted">
            Your local job-search command centre. AI providers are optional; nothing leaves this
            machine unless you configure a remote provider.
          </p>
        </div>
        <button className="btn" onClick={reload}>
          Refresh
        </button>
      </div>
      <ErrorBox error={error} />

      {data && !data.profile_ready && (
        <div className="notice notice-warn">
          <strong>Profile not verified.</strong> Add your details and confirm they are accurate
          before matching or generating documents.{" "}
          <Link to="/profile">Go to profile</Link>
        </div>
      )}

      <div className="grid kpi">
        {KPI.map(([key, label]) => (
          <div className="kpi-card" key={key}>
            <div className="value">{data?.counts?.[key] ?? 0}</div>
            <div className="label">{label}</div>
          </div>
        ))}
        <div className="kpi-card">
          <div className="value">{data?.profile_completeness ?? 0}%</div>
          <div className="label">Profile completeness</div>
        </div>
      </div>

      <div className="split" style={{ marginTop: 18 }}>
        <div>
          <Card
            title="Top matches"
            actions={<Link className="btn btn-small" to="/jobs">All jobs</Link>}
          >
            {!data?.top_matches?.length ? (
              <Empty title="No matches yet">
                Add a job and run analysis to see evidence-based fit scores.
              </Empty>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Role</th>
                    <th>Score</th>
                    <th>Recommendation</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.top_matches.map((job) => (
                    <tr key={job.id}>
                      <td>
                        <Link to={`/jobs/${job.id}`} className="title">
                          {job.title || "Untitled role"}
                        </Link>
                        <div className="muted small">{job.company}</div>
                      </td>
                      <td>
                        <Score value={job.fit_score} />
                      </td>
                      <td>
                        {job.recommendation ? (
                          <Badge tone={job.recommendation === "strong_match" ? "good" : "info"}>
                            {job.recommendation.replace("_", " ")}
                          </Badge>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="small">{job.status.replaceAll("_", " ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card title="Recent activity">
            {!data?.recent_activity?.length ? (
              <Empty title="No activity yet">Actions appear here with timestamps.</Empty>
            ) : (
              data.recent_activity.map((entry) => (
                <div className={`activity-row ${entry.level}`} key={entry.id}>
                  <span className="dot" />
                  <div>
                    <strong>{entry.event.replaceAll("_", " ")}</strong>
                    <div className="muted small">{entry.message}</div>
                    <div className="muted small">{formatDate(entry.created_at)}</div>
                  </div>
                </div>
              ))
            )}
          </Card>
        </div>

        <div>
          <Card title="AI provider">
            {!data?.provider_status?.configured ? (
              <>
                <Empty title="No provider configured">
                  The app works offline with deterministic extraction and matching. Add a provider
                  for AI tailoring and answers.
                </Empty>
                <div style={{ marginTop: 12 }}>
                  <Link className="btn btn-primary" to="/providers">
                    Configure provider
                  </Link>
                </div>
              </>
            ) : (
              <div className="col">
                <div className="row gap wrap">
                  <strong>{String(data.provider_status.name)}</strong>
                  {Boolean(data.provider_status.is_local) ? (
                    <Badge tone="good">Local</Badge>
                  ) : (
                    <Badge tone="warn">Remote</Badge>
                  )}
                </div>
                <div className="muted small">Model: {String(data.provider_status.model)}</div>
                {Object.keys(lastTest).length > 0 && (
                    <div className="small">
                      Last test:{" "}
                      {lastTest.ok ? (
                        <Badge tone="good">ok</Badge>
                      ) : (
                        <Badge tone="bad">failed</Badge>
                      )}{" "}
                      <span className="muted">
                        {String(lastTest.message ?? "")}
                      </span>
                    </div>
                  )}
                <Link className="btn btn-small" to="/providers">
                  Manage providers
                </Link>
              </div>
            )}
          </Card>

          <Card title="Workflow">
            <ol style={{ paddingLeft: 18, margin: 0, fontSize: 13 }}>
              <li>Build and verify your profile.</li>
              <li>Add jobs by URL, manually or CSV/JSON.</li>
              <li>Analyze fit and shortlist.</li>
              <li>Generate a tailored CV, cover letter and answers.</li>
              <li>Approve documents, then open the application form.</li>
              <li>Review the browser form and submit explicitly.</li>
            </ol>
          </Card>
        </div>
      </div>
    </div>
  );
}
