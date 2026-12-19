import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import {
  Badge,
  Card,
  CommaEditor,
  Empty,
  ErrorBox,
  Field,
  LinesEditor,
  Notice,
  PageHeader,
  Spinner,
  useLoad,
} from "../components/ui";
import type { DocumentContent, Job, JobDocument } from "../types";

const KIND_LABEL: Record<string, string> = {
  cv: "CV",
  cover_letter: "Cover letter",
  answers: "Answers",
};

export default function Documents() {
  const { data, error, loading, reload } = useLoad(
    () => api.get<JobDocument[]>("/api/documents"),
    []
  );
  const jobsLoad = useLoad(() => api.get<{ items: Job[] }>("/api/jobs?limit=500"), []);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [content, setContent] = useState<DocumentContent | null>(null);
  const [filterKind, setFilterKind] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  const docs = (data ?? []).filter(
    (doc) => (!filterKind || doc.kind === filterKind) && (!filterStatus || doc.status === filterStatus)
  );
  const selected = docs.find((doc) => doc.id === selectedId) ?? null;

  useEffect(() => {
    if (selected) setContent(JSON.parse(JSON.stringify(selected.content)));
  }, [selectedId, selected?.id]);

  function jobTitle(jobId: number | null): string {
    if (!jobId) return "Master";
    const job = jobsLoad.data?.items?.find((item) => item.id === jobId);
    return job ? `${job.title || "Role"} · ${job.company}` : `Job #${jobId}`;
  }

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

  async function saveEdits() {
    if (!selected || !content) return;
    await run(async () => {
      await api.patch(`/api/documents/${selected.id}`, {
        content,
        change_summary: "Edited by user; returned to draft.",
      });
      reload();
      setMessage("Edits saved. The document is a draft until you approve it again.");
    });
  }

  async function approve() {
    if (!selected) return;
    await run(async () => {
      await api.post(`/api/documents/${selected.id}/approve`);
      reload();
      setMessage("Approved. The document can now be attached to an application.");
    });
  }

  async function regenerate() {
    if (!selected) return;
    await run(async () => {
      const created = await api.post<JobDocument>(
        `/api/documents/${selected.id}/regenerate?tone=professional&length=concise`
      );
      reload();
      setSelectedId(created.id);
      setMessage(`Regenerated as version ${created.version}. Review it before approving.`);
    });
  }

  async function remove() {
    if (!selected) return;
    if (!window.confirm("Delete this draft document?")) return;
    await run(async () => {
      await api.del(`/api/documents/${selected.id}?confirm=DELETE`);
      setSelectedId(null);
      reload();
      setMessage("Draft deleted.");
    });
  }

  return (
    <div>
      <PageHeader
        title="Documents"
        subtitle="Every generated document is a draft until you approve it. Approved versions are immutable for applications."
      />
      <ErrorBox error={actionError || error} />
      {message && <Notice>{message}</Notice>}

      <div className="split">
        <Card
          title={`Library (${docs.length})`}
          actions={
            <div className="row gap wrap">
              <select value={filterKind} onChange={(event) => setFilterKind(event.target.value)}>
                <option value="">All kinds</option>
                <option value="cv">CV</option>
                <option value="cover_letter">Cover letter</option>
                <option value="answers">Answers</option>
              </select>
              <select value={filterStatus} onChange={(event) => setFilterStatus(event.target.value)}>
                <option value="">All statuses</option>
                <option value="draft">Draft</option>
                <option value="approved">Approved</option>
              </select>
            </div>
          }
        >
          {loading && !data ? (
            <Spinner />
          ) : !docs.length ? (
            <Empty title="No documents">
              Generate documents from a job page after verifying your profile.
            </Empty>
          ) : (
            <div className="list">
              {docs.map((doc) => (
                <button
                  key={doc.id}
                  className="list-item"
                  style={{
                    textAlign: "left",
                    cursor: "pointer",
                    background: selectedId === doc.id ? "#f6f7ff" : "white",
                    borderColor: selectedId === doc.id ? "#b9bdf5" : undefined,
                  }}
                  onClick={() => setSelectedId(doc.id)}
                >
                  <div>
                    <div className="row gap wrap">
                      <strong>
                        {KIND_LABEL[doc.kind] ?? doc.kind} · {doc.title}
                      </strong>
                      <Badge tone={doc.status === "approved" ? "good" : "info"}>{doc.status}</Badge>
                      <span className="muted small">v{doc.version}</span>
                    </div>
                    <div className="muted small">{jobTitle(doc.job_id)}</div>
                    <div className="muted small">{doc.change_summary}</div>
                    {doc.issues?.length > 0 && (
                      <div className="small" style={{ color: "#8a5a00" }}>
                        {doc.issues.length} review note(s)
                      </div>
                    )}
                  </div>
                </button>
              ))}
            </div>
          )}
        </Card>

        <div>
          {!selected || !content ? (
            <Card>
              <Empty title="Select a document">Pick one from the library to review and edit.</Empty>
            </Card>
          ) : (
            <>
              <Card
                title={
                  <span className="row gap wrap">
                    {KIND_LABEL[selected.kind] ?? selected.kind}
                    <Badge tone={selected.status === "approved" ? "good" : "info"}>
                      {selected.status}
                    </Badge>
                  </span>
                }
                actions={<Link className="btn btn-small" to={`/jobs/${selected.job_id}`}>Job</Link>}
              >
                <p className="muted small">{selected.change_summary}</p>
                <p className="muted small">
                  {selected.provider_name
                    ? `${selected.provider_name}${selected.model ? ` / ${selected.model}` : ""} · prompt ${selected.prompt_version}`
                    : "Deterministic fallback content (no AI provider used)."}
                </p>
                {selected.issues?.length > 0 && (
                  <div className="notice notice-warn">
                    <strong>Grounding review:</strong>
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                      {selected.issues.map((issue, index) => (
                        <li key={index}>{issue}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {selected.kind === "cv" && (
                  <>
                    <Field label="Professional summary">
                      <textarea
                        rows={4}
                        value={content.summary}
                        onChange={(event) => setContent({ ...content, summary: event.target.value })}
                      />
                    </Field>
                    <Field label="Skills" hint="Comma-separated. Unsupported skills are removed on save.">
                      <CommaEditor
                        values={content.skills}
                        onChange={(skills) => setContent({ ...content, skills })}
                      />
                    </Field>
                    {content.experience.map((item, index) => (
                      <details key={index}>
                        <summary>
                          {item.title} {item.employer ? `at ${item.employer}` : ""} ·{" "}
                          {item.start_date}–{item.end_date}
                        </summary>
                        <Field label="Bullets" hint="Only facts already in your profile.">
                          <LinesEditor
                            rows={5}
                            values={item.bullets}
                            onChange={(bullets) =>
                              setContent({
                                ...content,
                                experience: content.experience.map((entry, current) =>
                                  current === index ? { ...entry, bullets } : entry
                                ),
                              })
                            }
                          />
                        </Field>
                      </details>
                    ))}
                  </>
                )}

                {selected.kind === "cover_letter" && (
                  <Field label="Cover letter">
                    <textarea
                      rows={18}
                      value={content.cover_letter}
                      onChange={(event) =>
                        setContent({ ...content, cover_letter: event.target.value })
                      }
                    />
                  </Field>
                )}

                {selected.kind === "answers" && (
                  <>
                    {content.answers.map((answer, index) => (
                      <div key={index} className="list-item" style={{ flexDirection: "column" }}>
                        <strong className="small">{answer.question}</strong>
                        <textarea
                          rows={3}
                          value={answer.answer}
                          placeholder="Needs your input — never invented by the app."
                          onChange={(event) =>
                            setContent({
                              ...content,
                              answers: content.answers.map((entry, current) =>
                                current === index
                                  ? { ...entry, answer: event.target.value, needs_confirmation: false }
                                  : entry
                              ),
                            })
                          }
                        />
                        {answer.needs_confirmation && (
                          <Badge tone="warn">needs your confirmation</Badge>
                        )}
                      </div>
                    ))}
                    {!content.answers.length && <Empty title="No application questions detected" />}
                  </>
                )}

                <div className="row gap wrap" style={{ marginTop: 14 }}>
                  <button className="btn btn-primary" onClick={saveEdits} disabled={busy}>
                    Save edits
                  </button>
                  <button className="btn" onClick={approve} disabled={busy}>
                    Approve
                  </button>
                  <button className="btn" onClick={regenerate} disabled={busy}>
                    Regenerate
                  </button>
                  <button
                    className="btn"
                    onClick={() =>
                      window.open(`/api/documents/${selected.id}/download?format=docx`, "_blank")
                    }
                  >
                    Download DOCX
                  </button>
                  <button
                    className="btn"
                    onClick={() =>
                      window.open(`/api/documents/${selected.id}/download?format=pdf`, "_blank")
                    }
                  >
                    Download PDF
                  </button>
                  {selected.status !== "approved" && (
                    <button className="btn btn-danger" onClick={remove} disabled={busy}>
                      Delete
                    </button>
                  )}
                </div>
              </Card>

              <Card title="Plain text preview">
                <pre className="code">{selected.text}</pre>
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
