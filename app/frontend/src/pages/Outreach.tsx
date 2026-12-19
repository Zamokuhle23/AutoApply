import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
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
import type { Contact, Job, Outreach, SMTPSettings } from "../types";

export default function OutreachPage() {
  const [params] = useSearchParams();
  const jobsLoad = useLoad(() => api.get<{ items: Job[] }>("/api/jobs?limit=500"), []);
  const contactsLoad = useLoad(() => api.get<Contact[]>("/api/outreach/contacts"), []);
  const draftsLoad = useLoad(() => api.get<Outreach[]>("/api/outreach"), []);
  const settingsLoad = useLoad(() => api.get<SMTPSettings>("/api/outreach/settings"), []);

  const [smtp, setSmtp] = useState({
    host: "",
    port: 587,
    username: "",
    from_email: "",
    from_name: "",
    use_tls: true,
    use_ssl: false,
    daily_limit: 10,
    password: "",
  });
  const [contactForm, setContactForm] = useState({
    company: "",
    name: "",
    role: "founder",
    email: "",
    job_id: params.get("job_id") ?? "",
  });
  const [scanJobId, setScanJobId] = useState(params.get("job_id") ?? "");
  const [foundEmails, setFoundEmails] = useState<string[]>([]);
  const [scanNotes, setScanNotes] = useState<string[]>([]);
  const [draftForm, setDraftForm] = useState({
    job_id: params.get("job_id") ?? "",
    contact_id: "",
    tone: "professional",
    angle: "",
  });
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [editSubject, setEditSubject] = useState("");
  const [editBody, setEditBody] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (settingsLoad.data) {
      setSmtp((current) => ({
        ...current,
        host: settingsLoad.data!.host,
        port: settingsLoad.data!.port,
        username: settingsLoad.data!.username,
        from_email: settingsLoad.data!.from_email,
        from_name: settingsLoad.data!.from_name,
        use_tls: settingsLoad.data!.use_tls,
        use_ssl: settingsLoad.data!.use_ssl,
        daily_limit: settingsLoad.data!.daily_limit,
      }));
    }
  }, [settingsLoad.data]);

  const selected = draftsLoad.data?.find((draft) => draft.id === selectedId) ?? null;
  useEffect(() => {
    if (selected) {
      setEditSubject(selected.subject);
      setEditBody(selected.body);
    }
  }, [selectedId, selected?.id]);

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

  async function saveSmtp() {
    await run(async () => {
      const payload: Record<string, unknown> = {
        ...smtp,
        port: Number(smtp.port),
        daily_limit: Number(smtp.daily_limit),
      };
      if (!smtp.password) delete payload.password;
      await api.put("/api/outreach/settings", payload);
      settingsLoad.reload();
      setSmtp((current) => ({ ...current, password: "" }));
      setMessage("SMTP settings saved. Test the connection before sending.");
    });
  }

  async function testSmtp() {
    await run(async () => {
      const result = await api.post<{ ok: boolean; message: string }>(
        "/api/outreach/settings/test"
      );
      setMessage(`SMTP test: ${result.ok ? "ok" : "failed"} — ${result.message}`);
    });
  }

  async function addContact() {
    await run(async () => {
      await api.post("/api/outreach/contacts", {
        ...contactForm,
        job_id: contactForm.job_id ? Number(contactForm.job_id) : null,
      });
      contactsLoad.reload();
      setContactForm({ company: "", name: "", role: "founder", email: "", job_id: "" });
      setMessage("Contact saved.");
    });
  }

  async function scanForEmails() {
    if (!scanJobId) {
      setError("Choose a job to scan.");
      return;
    }
    await run(async () => {
      const result = await api.post<{ emails: string[]; notes: string[] }>(
        "/api/outreach/contacts/discover",
        { job_id: Number(scanJobId) }
      );
      setFoundEmails(result.emails);
      setScanNotes(result.notes);
      setMessage(
        result.emails.length
          ? `Found ${result.emails.length} public email(s) on the job page. Verify before using.`
          : "No public emails found on that page. Add a contact manually."
      );
    });
  }

  async function removeContact(contact: Contact) {
    if (!window.confirm(`Delete contact ${contact.email}?`)) return;
    await run(async () => {
      await api.del(`/api/outreach/contacts/${contact.id}`);
      contactsLoad.reload();
      setMessage("Contact deleted.");
    });
  }

  async function generateDraft() {
    if (!draftForm.job_id || !draftForm.contact_id) {
      setError("Choose a job and a contact first.");
      return;
    }
    await run(async () => {
      const draft = await api.post<Outreach>("/api/outreach/drafts", {
        job_id: Number(draftForm.job_id),
        contact_id: Number(draftForm.contact_id),
        tone: draftForm.tone,
        angle: draftForm.angle,
      });
      draftsLoad.reload();
      setSelectedId(draft.id);
      setMessage(
        "Draft created. Review the wording, resolve any flags, then approve it before sending."
      );
    });
  }

  async function saveEdits() {
    if (!selected) return;
    await run(async () => {
      await api.patch(`/api/outreach/${selected.id}`, {
        subject: editSubject,
        body: editBody,
      });
      draftsLoad.reload();
      setMessage("Draft saved and returned to draft status.");
    });
  }

  async function approve() {
    if (!selected) return;
    await run(async () => {
      await api.post(`/api/outreach/${selected.id}/approve`);
      draftsLoad.reload();
      setMessage("Draft approved. It can now be sent with explicit confirmation.");
    });
  }

  async function send() {
    if (!selected) return;
    await run(async () => {
      const result = await api.post<Outreach>(`/api/outreach/${selected.id}/send`, {
        confirm: confirmed,
        typed_confirmation: typed,
      });
      draftsLoad.reload();
      setConfirmed(false);
      setTyped("");
      setMessage(`Email sent to ${result.contact_email}. Message-ID: ${result.message_id ?? "—"}`);
    });
  }

  async function removeDraft(draft: Outreach) {
    if (!window.confirm("Delete this draft?")) return;
    await run(async () => {
      await api.del(`/api/outreach/${draft.id}?confirm=DELETE`);
      setSelectedId(null);
      draftsLoad.reload();
      setMessage("Draft deleted.");
    });
  }

  return (
    <div>
      <PageHeader
        title="Founder & HR outreach"
        subtitle="Personal, grounded emails sent from your own mailbox. Drafts require approval; sending requires typing SEND."
        actions={
          <Link className="btn" to="/jobs" target="_blank">
            Find a job
          </Link>
        }
      />
      <ErrorBox error={error || settingsLoad.error || contactsLoad.error || draftsLoad.error} />
      {message && <Notice>{message}</Notice>}
      <Notice tone="warn">
        Only email people you have a legitimate reason to contact, keep the opt-out line, and follow
        GDPR/local rules. AutoApply never sends automatically or in bulk, and keeps a send record.
      </Notice>

      <div className="split">
        <div>
          <Card title="Draft a founder / HR email">
            <div className="form-grid">
              <Field label="Job">
                <select
                  value={draftForm.job_id}
                  onChange={(event) => setDraftForm({ ...draftForm, job_id: event.target.value })}
                >
                  <option value="">Select a job…</option>
                  {(jobsLoad.data?.items ?? []).map((job) => (
                    <option key={job.id} value={job.id}>
                      {job.title} · {job.company}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Contact">
                <select
                  value={draftForm.contact_id}
                  onChange={(event) =>
                    setDraftForm({ ...draftForm, contact_id: event.target.value })
                  }
                >
                  <option value="">Select a contact…</option>
                  {(contactsLoad.data ?? []).map((contact) => (
                    <option key={contact.id} value={contact.id}>
                      {contact.name || contact.email} · {contact.company} ({contact.role})
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Tone">
                <select
                  value={draftForm.tone}
                  onChange={(event) => setDraftForm({ ...draftForm, tone: event.target.value })}
                >
                  <option value="professional">Professional</option>
                  <option value="direct">Direct</option>
                  <option value="warm">Warm</option>
                </select>
              </Field>
            </div>
            <Field label="Optional angle" hint="A specific reason you're reaching out. Never invented.">
              <textarea
                rows={2}
                value={draftForm.angle}
                onChange={(event) => setDraftForm({ ...draftForm, angle: event.target.value })}
                placeholder="I built a similar Python data pipeline at Acme…"
              />
            </Field>
            <button className="btn btn-primary" onClick={generateDraft} disabled={busy}>
              Generate email draft
            </button>
            <p className="help" style={{ marginTop: 8 }}>
              No AI provider? A deterministic, profile-grounded draft is created instead.
            </p>
          </Card>

          <Card title={`Outreach (${draftsLoad.data?.length ?? 0})`}>
            {draftsLoad.loading && !draftsLoad.data ? (
              <Spinner />
            ) : !draftsLoad.data?.length ? (
              <Empty title="No outreach drafts" />
            ) : (
              <div className="list">
                {draftsLoad.data.map((draft) => (
                  <button
                    key={draft.id}
                    className="list-item"
                    style={{
                      textAlign: "left",
                      cursor: "pointer",
                      background: selectedId === draft.id ? "#f6f7ff" : "white",
                    }}
                    onClick={() => setSelectedId(draft.id)}
                  >
                    <div>
                      <div className="row gap wrap">
                        <strong>{draft.company}</strong>
                        <Badge tone={statusTone(draft.status)}>{draft.status}</Badge>
                        {draft.issues.length > 0 && <Badge tone="warn">{draft.issues.length} flags</Badge>}
                      </div>
                      <div className="small">{draft.subject}</div>
                      <div className="muted small">
                        {draft.contact_name || "contact"} · {draft.contact_email} ·{" "}
                        {formatDate(draft.sent_at || draft.created_at)}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </Card>

          {selected && (
            <Card
              title="Selected draft"
              actions={
                <button className="btn btn-small" onClick={() => setSelectedId(null)}>
                  Close
                </button>
              }
            >
              <div className="row gap wrap" style={{ marginBottom: 10 }}>
                <Badge tone={statusTone(selected.status)}>{selected.status}</Badge>
                <span className="muted small">
                  To: {selected.contact_name || "—"} &lt;{selected.contact_email}&gt;
                </span>
                {selected.job_id && (
                  <Link className="small" to={`/jobs/${selected.job_id}`}>
                    View job
                  </Link>
                )}
              </div>
              {selected.issues.length > 0 && (
                <div className="notice notice-warn">
                  <strong>Review flags:</strong>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                    {selected.issues.map((issue, index) => (
                      <li key={index}>{issue}</li>
                    ))}
                  </ul>
                  Edit and save to clear flags before approval.
                </div>
              )}
              <Field label="Subject">
                <input
                  value={editSubject}
                  onChange={(event) => setEditSubject(event.target.value)}
                  disabled={selected.status === "sent"}
                />
              </Field>
              <Field label="Body">
                <textarea
                  rows={16}
                  value={editBody}
                  onChange={(event) => setEditBody(event.target.value)}
                  disabled={selected.status === "sent"}
                />
              </Field>
              <div className="row gap wrap">
                {selected.status !== "sent" && (
                  <>
                    <button className="btn" onClick={saveEdits} disabled={busy}>
                      Save edits
                    </button>
                    <button className="btn btn-primary" onClick={approve} disabled={busy}>
                      Approve
                    </button>
                  </>
                )}
                <button
                  className="btn btn-danger"
                  onClick={() => removeDraft(selected)}
                  disabled={busy || selected.status === "sent"}
                >
                  Delete
                </button>
              </div>
              {selected.status === "approved" && (
                <>
                  <div className="divider" />
                  <h3>Send email</h3>
                  <label className="checkbox-line">
                    <input
                      type="checkbox"
                      checked={confirmed}
                      onChange={(event) => setConfirmed(event.target.checked)}
                    />
                    I reviewed the recipient, subject and body, and I am sending this myself.
                  </label>
                  <Field label="Type SEND to confirm">
                    <input value={typed} onChange={(event) => setTyped(event.target.value)} />
                  </Field>
                  <button
                    className="btn btn-primary"
                    onClick={send}
                    disabled={busy || !confirmed || typed.trim().toUpperCase() !== "SEND"}
                  >
                    Send email
                  </button>
                </>
              )}
              {selected.status === "sent" && (
                <p className="small muted">
                  Sent {formatDate(selected.sent_at)} · Message-ID {selected.message_id}
                </p>
              )}
            </Card>
          )}
        </div>

        <div>
          <Card title="SMTP mailbox">
            <p className="help">
              Use your own mailbox (an app password for Gmail/Outlook is usually required). The
              password is stored in the OS keyring and never shown again.
            </p>
            <div className="form-grid">
              <Field label="SMTP host">
                <input value={smtp.host} onChange={(event) => setSmtp({ ...smtp, host: event.target.value })} />
              </Field>
              <Field label="Port">
                <input
                  type="number"
                  value={smtp.port}
                  onChange={(event) => setSmtp({ ...smtp, port: Number(event.target.value) })}
                />
              </Field>
              <Field label="Username">
                <input
                  value={smtp.username}
                  onChange={(event) => setSmtp({ ...smtp, username: event.target.value })}
                />
              </Field>
              <Field label="From email">
                <input
                  value={smtp.from_email}
                  onChange={(event) => setSmtp({ ...smtp, from_email: event.target.value })}
                />
              </Field>
              <Field label="From name">
                <input
                  value={smtp.from_name}
                  onChange={(event) => setSmtp({ ...smtp, from_name: event.target.value })}
                />
              </Field>
              <Field label="Daily send limit">
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={smtp.daily_limit}
                  onChange={(event) => setSmtp({ ...smtp, daily_limit: Number(event.target.value) })}
                />
              </Field>
              <Field
                label="Password / app password"
                hint={settingsLoad.data?.has_password ? "A password is stored. Leave blank to keep it." : undefined}
              >
                <input
                  type="password"
                  value={smtp.password}
                  onChange={(event) => setSmtp({ ...smtp, password: event.target.value })}
                  autoComplete="off"
                />
              </Field>
            </div>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={smtp.use_tls}
                onChange={(event) => setSmtp({ ...smtp, use_tls: event.target.checked })}
              />
              Use STARTTLS (usually port 587)
            </label>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={smtp.use_ssl}
                onChange={(event) => setSmtp({ ...smtp, use_ssl: event.target.checked })}
              />
              Use SSL/TLS (usually port 465)
            </label>
            <div className="row gap wrap">
              <button className="btn btn-primary" onClick={saveSmtp} disabled={busy}>
                Save settings
              </button>
              <button className="btn" onClick={testSmtp} disabled={busy}>
                Test connection
              </button>
            </div>
            <p className="help" style={{ marginTop: 8 }}>
              Status:{" "}
              {settingsLoad.data?.configured ? (
                <Badge tone="good">configured</Badge>
              ) : (
                <Badge tone="warn">not configured</Badge>
              )}
            </p>
          </Card>

          <Card title="Find a public contact email">
            <Field label="Scan a job's application page" hint="One page only, public mailto: and text emails.">
              <select value={scanJobId} onChange={(event) => setScanJobId(event.target.value)}>
                <option value="">Select a job…</option>
                {(jobsLoad.data?.items ?? []).map((job) => (
                  <option key={job.id} value={job.id}>
                    {job.title} · {job.company}
                  </option>
                ))}
              </select>
            </Field>
            <button className="btn" onClick={scanForEmails} disabled={busy || !scanJobId}>
              Scan page for public emails
            </button>
            {scanNotes.map((note, index) => (
              <p className="help" key={index}>
                {note}
              </p>
            ))}
            {foundEmails.length > 0 && (
              <div className="tags" style={{ marginTop: 8 }}>
                {foundEmails.map((email) => (
                  <button
                    key={email}
                    className="tag tag-info"
                    style={{ cursor: "pointer" }}
                    onClick={() => {
                      const job = jobsLoad.data?.items.find(
                        (item) => String(item.id) === scanJobId
                      );
                      setContactForm({
                        ...contactForm,
                        email,
                        company: contactForm.company || job?.company || "",
                        job_id: scanJobId,
                      });
                    }}
                  >
                    {email}
                  </button>
                ))}
              </div>
            )}
            <p className="help" style={{ marginTop: 8 }}>
              Founder emails are often not public. Add them manually if you know them; never buy or
              harvest contact lists.
            </p>
          </Card>

          <Card title="Add a contact">
            <div className="form-grid">
              <Field label="Company">
                <input
                  value={contactForm.company}
                  onChange={(event) =>
                    setContactForm({ ...contactForm, company: event.target.value })
                  }
                />
              </Field>
              <Field label="Name">
                <input
                  value={contactForm.name}
                  onChange={(event) => setContactForm({ ...contactForm, name: event.target.value })}
                />
              </Field>
              <Field label="Role">
                <select
                  value={contactForm.role}
                  onChange={(event) => setContactForm({ ...contactForm, role: event.target.value })}
                >
                  <option value="founder">Founder</option>
                  <option value="ceo">CEO</option>
                  <option value="hr">HR</option>
                  <option value="recruiter">Recruiter</option>
                  <option value="hiring_manager">Hiring manager</option>
                  <option value="other">Other</option>
                </select>
              </Field>
              <Field label="Email">
                <input
                  value={contactForm.email}
                  onChange={(event) => setContactForm({ ...contactForm, email: event.target.value })}
                  placeholder="founder@startup.com"
                />
              </Field>
              <Field label="Linked job (optional)">
                <select
                  value={contactForm.job_id}
                  onChange={(event) =>
                    setContactForm({ ...contactForm, job_id: event.target.value })
                  }
                >
                  <option value="">None</option>
                  {(jobsLoad.data?.items ?? []).map((job) => (
                    <option key={job.id} value={job.id}>
                      {job.title} · {job.company}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <button className="btn btn-primary" onClick={addContact} disabled={busy}>
              Save contact
            </button>
            <p className="help" style={{ marginTop: 8 }}>
              Public emails can sometimes be found on a job page via the API. No email harvesting or
              purchased lists.
            </p>
          </Card>

          <Card title={`Contacts (${contactsLoad.data?.length ?? 0})`}>
            {!contactsLoad.data?.length ? (
              <Empty title="No contacts yet" />
            ) : (
              <div className="list">
                {contactsLoad.data.map((contact) => (
                  <div className="list-item" key={contact.id}>
                    <div>
                      <strong>{contact.company}</strong>
                      <div className="small">
                        {contact.name || "contact"} · {contact.role}
                      </div>
                      <div className="muted small">{contact.email}</div>
                    </div>
                    <button
                      className="btn btn-small btn-danger"
                      onClick={() => removeContact(contact)}
                      disabled={busy}
                    >
                      Delete
                    </button>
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
