import { useEffect, useState } from "react";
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
  formatDate,
  statusTone,
  useLoad,
} from "../components/ui";

type Campaign = { id: number; name: string; auto_send: boolean };

type Quality = {
  ai?: Record<string, number> | null;
  ai_dimensions?: Record<string, number>;
  dimensions?: Record<string, number>;
  deterministic?: Record<string, unknown>;
  overall?: number;
  threshold?: number;
  issues?: string[];
  unsupported_claims?: string[];
  review_flags?: string[];
  approval_allowed?: boolean;
  why_this_startup?: string;
  why_this_founder?: string;
  business_opportunity?: string;
  skills_relevance?: string;
  evidence_support?: string;
};

type Evidence = {
  id: string;
  url: string;
  page_title: string;
  quote: string;
  confidence: number;
};

type Email = {
  id: number;
  campaign_id: number;
  startup_id: number;
  contact_id: number;
  startup_name: string;
  contact_type: string;
  founder_names: string[];
  recipient_name: string;
  recipient_email: string;
  subject: string;
  body: string;
  word_count: number;
  personalization_score: number | null;
  personalization_rationale: string;
  evidence: Evidence[];
  quality: Quality;
  quality_scores: Record<string, number>;
  review_flags: string[];
  similarity_warning: string;
  status: string;
  delivery_status: string;
  issues: string[];
  generation_attempts: number;
  review_notes: string;
  approved_at: string | null;
  sent_at: string | null;
  generated_at: string | null;
  opportunity_title: string;
  opportunity_status: string;
  opportunity_evidence: Evidence[];
  research_status: string;
  research_review_status: string;
  research_summary: {
    description: string;
    products: string[];
    value_proposition: string;
  };
};

export default function FounderEmails() {
  const campaignsLoad = useLoad(
    () => api.get<Campaign[]>("/api/founder-outreach/campaigns"),
    []
  );
  const [campaignId, setCampaignId] = useState("");
  const [status, setStatus] = useState("");
  const [minScore, setMinScore] = useState("");
  const [autoApprove, setAutoApprove] = useState(false);
  const [includeCompany, setIncludeCompany] = useState(false);
  const [includeTeam, setIncludeTeam] = useState(false);
  const [recipientFilter, setRecipientFilter] = useState("all");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [selectedEmailId, setSelectedEmailId] = useState<number | null>(null);
  const [edit, setEdit] = useState({ subject: "", body: "", review_notes: "" });
  const [bulkConfirm, setBulkConfirm] = useState(false);
  const [bulkTyped, setBulkTyped] = useState("");
  const [preview, setPreview] = useState(false);
  const [timeline, setTimeline] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!campaignId && campaignsLoad.data?.length) {
      setCampaignId(String(campaignsLoad.data[0].id));
    }
  }, [campaignsLoad.data, campaignId]);

  const query = new URLSearchParams();
  if (campaignId) query.set("campaign_id", campaignId);
  if (status) query.set("status", status);
  if (minScore) query.set("min_score", minScore);
  const emailsLoad = useLoad(
    () =>
      campaignId
        ? api.get<Email[]>(`/api/founder-outreach/emails?${query.toString()}`)
        : Promise.resolve([] as Email[]),
    [campaignId, status, minScore]
  );

  const selected =
    emailsLoad.data?.find((email) => email.id === selectedEmailId) ?? null;
  const visibleEmails = (emailsLoad.data ?? []).filter((email) =>
    recipientFilter === "all" ? true : email.contact_type === recipientFilter
  );
  useEffect(() => {
    if (!selectedEmailId && emailsLoad.data?.length) {
      setSelectedEmailId(emailsLoad.data[0].id);
    }
    if (selected) {
      setEdit({
        subject: selected.subject,
        body: selected.body,
        review_notes: selected.review_notes,
      });
      setPreview(false);
    }
  }, [selectedEmailId, selected?.id, emailsLoad.data]);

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

  async function prepareCampaign() {
    if (!campaignId) return;
    await run(async () => {
      await api.patch(`/api/founder-outreach/campaigns/${campaignId}/execution`, {
        include_company_inboxes: includeCompany,
        include_team_members: includeTeam,
      });
      const result = await api.post<{
        ready: number;
        needs_review: number;
        startups: Array<{ startup_name: string }>;
      }>(`/api/founder-outreach/campaigns/${campaignId}/prepare`, {
        auto_approve_clean: autoApprove,
        max_startups: 10,
      });
      emailsLoad.reload();
      setMessage(
        `Pipeline prepared ${result.startups.length} startup(s): ${result.ready} ready, ${result.needs_review} need review. ` +
          (result.needs_review
            ? "Approve the new research/opportunities, then use Generate emails only."
            : "")
      );
    });
  }

  async function generateCampaign() {
    if (!campaignId) return;
    await run(async () => {
      const result = await api.post<{
        attempted: number;
        generated: number;
        failed: number;
      }>(`/api/founder-outreach/campaigns/${campaignId}/emails/generate`);
      emailsLoad.reload();
      setSelectedIds([]);
      setMessage(
        `Generation attempted ${result.attempted}: ${result.generated} generated, ${result.failed} failed or ineligible.`
      );
    });
  }

  async function regenerateCampaign() {
    if (!campaignId) return;
    if (
      !window.confirm(
        "Regenerate all eligible unsent drafts in this campaign? Sent emails will not be changed."
      )
    ) {
      return;
    }
    await run(async () => {
      const result = await api.post<{
        attempted: number;
        generated: number;
        failed: number;
      }>(`/api/founder-outreach/campaigns/${campaignId}/emails/generate?force=true`);
      emailsLoad.reload();
      setSelectedIds([]);
      setMessage(
        `Bulk regeneration attempted ${result.attempted}: ${result.generated} generated, ${result.failed} failed or ineligible.`
      );
    });
  }

  async function saveEdit() {
    if (!selected) return;
    await run(async () => {
      await api.patch(`/api/founder-outreach/emails/${selected.id}`, edit);
      emailsLoad.reload();
      setMessage("Email saved and quality checks re-run. Approval is still required.");
    });
  }

  async function approve(email: Email) {
    await run(async () => {
      await api.post(`/api/founder-outreach/emails/${email.id}/approve`, {
        notes: "Approved in founder email review.",
      });
      emailsLoad.reload();
      setMessage("Email approved. Nothing has been sent.");
    });
  }

  async function reject(email: Email) {
    if (!window.confirm("Reject this email draft?")) return;
    await run(async () => {
      await api.post(`/api/founder-outreach/emails/${email.id}/reject`, {
        reason: "Rejected in founder email review.",
      });
      emailsLoad.reload();
      setMessage("Email rejected.");
    });
  }

  async function regenerate(email: Email) {
    await run(async () => {
      const result = await api.post<{ status: string; error: string }>(
        `/api/founder-outreach/emails/${email.id}/regenerate`
      );
      emailsLoad.reload();
      if (result.status === "failed") setError(result.error || "Regeneration failed.");
      else setMessage("Email regenerated. Review the new quality evaluation.");
    });
  }

  async function loadTimeline(email: Email) {
    await run(async () => {
      const data = await api.get<any>(`/api/founder-outreach/contacts/${email.contact_id}/timeline`);
      setTimeline(data);
    });
  }

  function gmailComposeUrl(email: Email, useEdits: boolean): string {
    const body = useEdits ? edit.body || email.body : email.body;
    const subject = useEdits ? edit.subject || email.subject : email.subject;
    const base = "https://mail.google.com/mail/";
    const params = new URLSearchParams({
      view: "cm",
      fs: "1",
      to: email.recipient_email,
      su: subject,
    });
    return base + "?" + params.toString() + "&body=" + encodeURIComponent(body);
  }

  async function openGmailWindow(email: Email, useEdits: boolean): Promise<void> {
    const body = useEdits ? edit.body || email.body : email.body;
    const url = gmailComposeUrl(email, useEdits);
    if (url.length > 1900) {
      await navigator.clipboard.writeText(body);
      const base = "https://mail.google.com/mail/";
      const params = new URLSearchParams({
        view: "cm",
        fs: "1",
        to: email.recipient_email,
        su: useEdits ? edit.subject || email.subject : email.subject,
      });
      window.open(base + "?" + params.toString(), "_blank", "noopener,noreferrer");
      setMessage(
        "Gmail compose opened without the long body because the URL was too large. The body was copied to your clipboard; paste it into Gmail and click Send manually."
      );
    } else {
      window.open(url, "_blank", "noopener,noreferrer");
      setMessage(
        "Gmail compose opened with the recipient, subject and body prefilled. Review it and click Send manually. The app cannot confirm manual delivery."
      );
    }
  }

  async function openInGmail(email: Email) {
    await run(async () => {
      await openGmailWindow(email, email.id === selected?.id);
    });
  }

  async function markSentAndOpenNext(email: Email) {
    if (!window.confirm("Mark this email as sent and open the next draft? Only do this after you sent it in Gmail.")) {
      return;
    }
    await run(async () => {
      const current = emailsLoad.data ?? [];
      const index = current.findIndex((item) => item.id === email.id);
      const next = current
        .slice(index + 1)
        .concat(current.slice(0, Math.max(0, index)))
        .find((item) => !["sent", "rejected", "cancelled"].includes(item.status));
      await api.post(`/api/founder-outreach/emails/${email.id}/mark-sent-manual`, {
        confirm: true,
        typed_confirmation: "SENT",
      });
      if (next) {
        setSelectedEmailId(next.id);
        await openGmailWindow(next, false);
      } else {
        setMessage("Marked as sent. No further unsent drafts remain.");
      }
      emailsLoad.reload();
    });
  }

  async function copyEmail(email: Email) {
    await run(async () => {
      await navigator.clipboard.writeText(`Subject: ${edit.subject || email.subject}\n\n${edit.body || email.body}`);
      setMessage("Subject and body copied. Paste them into Gmail and send manually.");
    });
  }

  async function markSentManually(email: Email) {
    if (!window.confirm("Have you already sent this email from Gmail? This only records it; it does not send.")) {
      return;
    }
    await run(async () => {
      const current = emailsLoad.data ?? [];
      const index = current.findIndex((item) => item.id === email.id);
      const next = current
        .slice(index + 1)
        .concat(current.slice(0, Math.max(0, index)))
        .find((item) => !["sent", "rejected", "cancelled"].includes(item.status));
      await api.post(`/api/founder-outreach/emails/${email.id}/mark-sent-manual`, {
        confirm: true,
        typed_confirmation: "SENT",
      });
      if (next) setSelectedEmailId(next.id);
      emailsLoad.reload();
      setMessage("Marked as sent manually through Gmail web. No provider delivery confirmation exists.");
    });
  }

  function nextEmail(email: Email) {
    const current = emailsLoad.data ?? [];
    const index = current.findIndex((item) => item.id === email.id);
    const next = current
      .slice(index + 1)
      .concat(current.slice(0, Math.max(0, index)))
      .find((item) => !["sent", "rejected", "cancelled"].includes(item.status));
    if (next) {
      setSelectedEmailId(next.id);
      setMessage("Moved to the next draft.");
    } else {
      setMessage("No further unsent drafts in this list.");
    }
  }

  async function bulkApprove() {
    await run(async () => {
      const result = await api.post<{ approved: number[]; failed: unknown[] }>(
        "/api/founder-outreach/emails/bulk-approve",
        {
          email_ids: selectedIds,
          confirm: bulkConfirm,
          typed_confirmation: bulkTyped,
        }
      );
      emailsLoad.reload();
      setSelectedIds([]);
      setBulkConfirm(false);
      setBulkTyped("");
      setMessage(
        `Bulk approval: ${result.approved.length} approved, ${result.failed.length} failed eligibility checks. Nothing was sent.`
      );
    });
  }

  function toggleSelected(id: number) {
    setSelectedIds((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : [...current, id]
    );
  }

  return (
    <div>
      <PageHeader
        title="Founder email drafts"
        subtitle="Review evidence-grounded email drafts. Approval is manual; Phase 4 does not send email."
      />
      <ErrorBox
        error={error || campaignsLoad.error || emailsLoad.error}
      />
      {message && <Notice>{message}</Notice>}
      <Notice tone="warn">
        Company inboxes, team-member addresses and contacts without verified founder identity are
        excluded. No email is sent or scheduled from this page.
      </Notice>

      <Card title="Campaign drafts">
        <div className="form-grid">
          <Field label="Campaign">
            <select value={campaignId} onChange={(event) => setCampaignId(event.target.value)}>
              <option value="">Select a campaign...</option>
              {(campaignsLoad.data ?? []).map((campaign) => (
                <option key={campaign.id} value={campaign.id}>
                  {campaign.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Status">
            <select value={status} onChange={(event) => setStatus(event.target.value)}>
              <option value="">All</option>
              <option value="draft">Draft</option>
              <option value="needs_review">Needs review</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="failed">Failed</option>
            </select>
          </Field>
          <Field label="Minimum score">
            <input
              type="number"
              min={0}
              max={100}
              value={minScore}
              onChange={(event) => setMinScore(event.target.value)}
              placeholder="e.g. 80"
            />
          </Field>
          <Field label="Recipient type">
            <select value={recipientFilter} onChange={(event) => setRecipientFilter(event.target.value)}>
              <option value="all">All recipients</option>
              <option value="founder">Founders only</option>
              <option value="company_inbox">Company inboxes only</option>
              <option value="team_member">Team members only</option>
            </select>
          </Field>
        </div>
        <div className="row gap wrap">
          <button className="btn btn-primary" onClick={prepareCampaign} disabled={busy || !campaignId}>
            Prepare campaign
          </button>
          <label className="row gap">
            <input
              type="checkbox"
              checked={autoApprove}
              onChange={(event) => setAutoApprove(event.target.checked)}
            />
            Auto-approve clean items
          </label>
          <label className="row gap">
            <input
              type="checkbox"
              checked={includeCompany}
              onChange={(event) => setIncludeCompany(event.target.checked)}
            />
            Include company inboxes (team greeting)
          </label>
          <label className="row gap">
            <input
              type="checkbox"
              checked={includeTeam}
              onChange={(event) => setIncludeTeam(event.target.checked)}
            />
            Include team-member contacts
          </label>
          <button className="btn" onClick={generateCampaign} disabled={busy || !campaignId}>
            Generate emails only
          </button>
          <button className="btn" onClick={regenerateCampaign} disabled={busy || !campaignId}>
            Regenerate all unsent drafts
          </button>
          {busy && <Spinner label="Preparing..." />}
        </div>
        <p className="muted">
          Prepare runs research, opportunity matching and draft generation, and now skips startups that
          already have an initial email so it can advance to the next batch. Auto-approval only applies
          to clean results with no hard failures; flagged or low-score items stay in review. Generate
          emails only uses contacts with approved research, an approved primary opportunity, and no
          existing initial email.
        </p>
      </Card>

      <div className="split">
        <div>
          <Card title="Drafts" actions={<span className="muted">{selectedIds.length} selected</span>}>
            {emailsLoad.loading && <Spinner />}
            {!emailsLoad.loading && !(emailsLoad.data ?? []).length && (
              <Empty title="No drafts yet">
                Generate drafts for eligible founder contacts in a campaign.
              </Empty>
            )}
            {visibleEmails.map((email) => (
              <label
                key={email.id}
                className="card"
                style={{
                  display: "block",
                  marginBottom: 10,
                  cursor: "pointer",
                  borderColor: selectedEmailId === email.id ? "var(--accent)" : undefined,
                }}
              >
                <div className="row gap">
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(email.id)}
                    onChange={() => toggleSelected(email.id)}
                    onClick={(event) => event.stopPropagation()}
                  />
                  <button
                    className="btn"
                    onClick={() => setSelectedEmailId(email.id)}
                    style={{ flex: 1, textAlign: "left" }}
                  >
                    <strong>{email.startup_name}</strong> ·{" "}
                    {email.contact_type === "founder"
                      ? email.founder_names.join(", ") || email.recipient_email
                      : email.contact_type === "company_inbox"
                        ? "Company inbox"
                        : "Team contact"}
                    <div className="muted">{email.subject || "(no subject)"}</div>
                  </button>
                  <Score value={email.personalization_score} />
                  <Badge tone={statusTone(email.status)}>{email.status}</Badge>
                  {email.delivery_status === "manual_gmail_web" && (
                    <Badge tone="warn">manual Gmail</Badge>
                  )}
                </div>
              </label>
            ))}
            {selectedIds.length > 0 && (
              <div className="row gap wrap" style={{ marginTop: 12 }}>
                <label className="row gap">
                  <input
                    type="checkbox"
                    checked={bulkConfirm}
                    onChange={(event) => setBulkConfirm(event.target.checked)}
                  />
                  I reviewed these drafts
                </label>
                <input
                  placeholder="Type APPROVE"
                  value={bulkTyped}
                  onChange={(event) => setBulkTyped(event.target.value)}
                />
                <button
                  className="btn btn-primary"
                  onClick={bulkApprove}
                  disabled={busy || !bulkConfirm || bulkTyped.toUpperCase() !== "APPROVE"}
                >
                  Bulk approve selected
                </button>
              </div>
            )}
          </Card>

          {selected && (
            <Card
              title={`Review · ${selected.startup_name}`}
              actions={<Badge tone={statusTone(selected.status)}>{selected.status}</Badge>}
            >
              <div className="row gap wrap">
                <Badge>To: {selected.recipient_email}</Badge>
                <Badge>
                  {selected.contact_type === "founder"
                    ? `Founder: ${selected.founder_names.join(", ")}`
                    : selected.contact_type === "company_inbox"
                      ? "Company inbox"
                      : "Team contact"}
                </Badge>
                <Badge>Research: {selected.research_review_status}</Badge>
                <Badge>Opportunity: {selected.opportunity_status}</Badge>
                <Score value={selected.personalization_score} />
              </div>
              <Notice>
                <strong>Startup summary:</strong> {selected.research_summary.description}
                <br />
                <strong>Approved opportunity:</strong> {selected.opportunity_title}
              </Notice>
              {selected.similarity_warning && <Notice tone="warn">{selected.similarity_warning}</Notice>}
              {(selected.review_flags.length > 0 || selected.issues.length > 0) && (
                <Notice tone="warn">
                  {[...selected.review_flags, ...selected.issues].join(" · ")}
                </Notice>
              )}
              <div className="form-grid">
                <Field label="Subject">
                  <input value={edit.subject} onChange={(event) => setEdit({ ...edit, subject: event.target.value })} />
                </Field>
                <Field label={`Body (${selected.word_count} words)`}>
                  <textarea rows={14} value={edit.body} onChange={(event) => setEdit({ ...edit, body: event.target.value })} />
                </Field>
                <Field label="Review notes">
                  <textarea rows={3} value={edit.review_notes} onChange={(event) => setEdit({ ...edit, review_notes: event.target.value })} />
                </Field>
              </div>
              <div className="row gap wrap">
                <button className="btn" onClick={saveEdit} disabled={busy}>Save edits</button>
                <button className="btn" onClick={() => setPreview(true)}>Preview</button>
                <button className="btn" onClick={() => openInGmail(selected)}>Open in Gmail</button>
                <button className="btn" onClick={() => copyEmail(selected)}>Copy email</button>
                <button
                  className="btn"
                  onClick={() => markSentManually(selected)}
                  disabled={busy || selected.status === "sent" || selected.status === "rejected" || selected.status === "cancelled"}
                >
                  Mark sent manually
                </button>
                <button
                  className="btn btn-primary"
                  onClick={() => markSentAndOpenNext(selected)}
                  disabled={busy || selected.status === "sent" || selected.status === "rejected" || selected.status === "cancelled"}
                >
                  Sent & open next
                </button>
                <button className="btn" onClick={() => nextEmail(selected)}>Next</button>
                <button className="btn" onClick={() => loadTimeline(selected)}>Timeline</button>
                <button className="btn" onClick={() => regenerate(selected)} disabled={busy}>Regenerate</button>
                <button
                  className="btn btn-primary"
                  onClick={() => approve(selected)}
                  disabled={busy || selected.status === "approved" || selected.status === "rejected" || selected.status === "sent"}
                >
                  Approve draft
                </button>
                <button className="btn" onClick={() => reject(selected)} disabled={busy || selected.status === "rejected" || selected.status === "sent"}>
                  Reject
                </button>
              </div>
              {timeline && (
                <div className="card" style={{ marginTop: 16 }}>
                  <h3>Contact timeline</h3>
                  <p className="muted">Contact status: {timeline.status}</p>
                  {(timeline.emails ?? []).map((item: any) => (
                    <div key={item.id} style={{ marginBottom: 8 }}>
                      <strong>{item.followup_index ? `Follow-up ${item.followup_index}` : "Initial email"}</strong>
                      {" · "}{item.status}
                      {item.sent_at && <span className="muted"> · sent {formatDate(item.sent_at)}</span>}
                      {item.reply_detected_at && <span className="muted"> · replied</span>}
                      {item.bounced_at && <span className="muted"> · bounced ({item.bounce_type})</span>}
                    </div>
                  ))}
                  {(timeline.events ?? []).map((item: any, index: number) => (
                    <div key={`${item.event}-${index}`} className="muted" style={{ marginBottom: 6 }}>
                      <strong>{item.event}</strong> · {formatDate(item.occurred_at)} · {item.detail}
                    </div>
                  ))}
                </div>
              )}
              {preview && (
                <div className="card" style={{ marginTop: 16 }}>
                  <h3>Email preview</h3>
                  <p><strong>To:</strong> {selected.recipient_name} &lt;{selected.recipient_email}&gt;</p>
                  <p><strong>Subject:</strong> {edit.subject}</p>
                  <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit" }}>{edit.body}</pre>
                </div>
              )}
            </Card>
          )}
        </div>

        <div>
          {selected && (
            <>
              <Card title="Quality evaluation">
                {Object.entries(selected.quality_scores || {}).map(([key, value]) => (
                  <div className="row" key={key} style={{ justifyContent: "space-between" }}>
                    <span>{key.replaceAll("_", " ")}</span>
                    <Score value={Number(value)} />
                  </div>
                ))}
                <p><strong>Threshold:</strong> {selected.quality.threshold ?? 80}</p>
                <p><strong>Attempts:</strong> {selected.generation_attempts}</p>
                <p><strong>Generated:</strong> {formatDate(selected.generated_at)}</p>
                {selected.quality.why_this_startup && <p><strong>Why this startup:</strong> {selected.quality.why_this_startup}</p>}
                {selected.quality.why_this_founder && <p><strong>Why this founder:</strong> {selected.quality.why_this_founder}</p>}
                {selected.quality.business_opportunity && <p><strong>Business opportunity:</strong> {selected.quality.business_opportunity}</p>}
                {selected.quality.evidence_support && <p><strong>Evidence support:</strong> {selected.quality.evidence_support}</p>}
                <p><strong>Personalization rationale:</strong> {selected.personalization_rationale}</p>
              </Card>

              <Card title="Evidence">
                {selected.evidence.length ? (
                  <ol>
                    {selected.evidence.map((item) => (
                      <li key={item.id}>
                        <a href={item.url} target="_blank" rel="noreferrer">
                          {item.page_title || item.url}
                        </a>
                        <blockquote>{item.quote}</blockquote>
                      </li>
                    ))}
                  </ol>
                ) : <p className="muted">No evidence selected.</p>}
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
