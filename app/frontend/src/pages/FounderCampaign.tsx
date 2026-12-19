import { useEffect, useState } from "react";
import { api } from "../api";
import {
  Badge,
  Card,
  ErrorBox,
  Field,
  Notice,
  PageHeader,
  Spinner,
  useLoad,
} from "../components/ui";

type Campaign = { id: number; name: string };

type Execution = {
  id: number;
  name: string;
  status: string;
  auto_send: boolean;
  campaign_approved_at: string | null;
  daily_limit: number;
  min_interval_seconds: number;
  max_interval_seconds: number;
  send_window_start: string;
  send_window_end: string;
  timezone: string;
  followups_enabled: boolean;
  max_followups: number;
  queue: Record<string, number>;
};

type Provider = {
  provider: "smtp" | "gmail";
  sender_name: string;
  from_email: string;
  reply_to: string;
  smtp_host: string;
  smtp_port: number;
  smtp_username: string;
  smtp_use_tls: boolean;
  smtp_use_ssl: boolean;
  gmail_client_id: string;
  public_base_url: string;
  compliance_text: string;
  sender_jurisdiction: string;
  has_smtp_password: boolean;
  has_gmail_client_secret: boolean;
  has_gmail_refresh_token: boolean;
  configured: boolean;
};

type QueueItem = {
  id: number;
  recipient_name: string;
  recipient_email: string;
  subject: string;
  status: string;
  scheduled_at: string | null;
  attempt_count: number;
  delivery_uncertain: boolean;
  error: string;
};

type Analytics = {
  counts: Record<string, number>;
  rates: Record<string, number>;
  delivery_note: string;
};

type Activity = { id: number; event: string; message: string; created_at: string };
type Suppression = { id: number; email: string; domain: string; reason: string; active: boolean };

export default function FounderCampaign() {
  const campaignsLoad = useLoad(
    () => api.get<Campaign[]>("/api/founder-outreach/campaigns"),
    []
  );
  const [campaignId, setCampaignId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [provider, setProvider] = useState<Provider | null>(null);
  const [providerForm, setProviderForm] = useState({
    provider: "smtp",
    sender_name: "",
    from_email: "",
    reply_to: "",
    smtp_host: "",
    smtp_port: 587,
    smtp_username: "",
    smtp_use_tls: true,
    smtp_use_ssl: false,
    gmail_client_id: "",
    public_base_url: "http://127.0.0.1:8000",
    compliance_text: "",
    sender_jurisdiction: "",
    password: "",
    client_secret: "",
    refresh_token: "",
    clear_password: false,
    clear_gmail_tokens: false,
  });
  const [testEmail, setTestEmail] = useState("");
  const [testConfirm, setTestConfirm] = useState(false);
  const [suppressionEmail, setSuppressionEmail] = useState("");
  const [suppressionDomain, setSuppressionDomain] = useState("");
  const [execForm, setExecForm] = useState({
    daily_limit: 10,
    min_interval_seconds: 180,
    max_interval_seconds: 300,
    send_window_start: "09:00",
    send_window_end: "17:00",
    timezone: "Africa/Mbabane",
    followups_enabled: false,
    max_followups: 2,
  });

  useEffect(() => {
    if (!campaignId && campaignsLoad.data?.length) {
      setCampaignId(String(campaignsLoad.data[0].id));
    }
  }, [campaignsLoad.data, campaignId]);

  const providerLoad = useLoad(
    () => api.get<Provider>("/api/founder-outreach/providers"),
    []
  );
  useEffect(() => {
    if (providerLoad.data) {
      const p = providerLoad.data;
      setProvider(p);
      setProviderForm((current) => ({
        ...current,
        provider: p.provider,
        sender_name: p.sender_name,
        from_email: p.from_email,
        reply_to: p.reply_to,
        smtp_host: p.smtp_host,
        smtp_port: p.smtp_port,
        smtp_username: p.smtp_username,
        smtp_use_tls: p.smtp_use_tls,
        smtp_use_ssl: p.smtp_use_ssl,
        gmail_client_id: p.gmail_client_id,
        public_base_url: p.public_base_url,
        compliance_text: p.compliance_text,
        sender_jurisdiction: p.sender_jurisdiction,
      }));
    }
  }, [providerLoad.data]);

  const executionLoad = useLoad(
    () =>
      campaignId
        ? api.get<Execution>(`/api/founder-outreach/campaigns/${campaignId}/execution`)
        : Promise.resolve(null as Execution | null),
    [campaignId]
  );
  const queueLoad = useLoad(
    () =>
      campaignId
        ? api.get<QueueItem[]>(`/api/founder-outreach/campaigns/${campaignId}/queue`)
        : Promise.resolve([] as QueueItem[]),
    [campaignId]
  );
  const analyticsLoad = useLoad(
    () =>
      campaignId
        ? api.get<Analytics>(`/api/founder-outreach/campaigns/${campaignId}/analytics`)
        : Promise.resolve(null as Analytics | null),
    [campaignId]
  );
  const activityLoad = useLoad(
    () =>
      campaignId
        ? api.get<Activity[]>(`/api/founder-outreach/campaigns/${campaignId}/activity`)
        : Promise.resolve([] as Activity[]),
    [campaignId]
  );
  const suppressionLoad = useLoad(
    () => api.get<Suppression[]>("/api/founder-outreach/suppression"),
    []
  );
  useEffect(() => {
    if (executionLoad.data) {
      const e = executionLoad.data;
      setExecForm({
        daily_limit: e.daily_limit,
        min_interval_seconds: e.min_interval_seconds,
        max_interval_seconds: e.max_interval_seconds,
        send_window_start: e.send_window_start,
        send_window_end: e.send_window_end,
        timezone: e.timezone,
        followups_enabled: e.followups_enabled,
        max_followups: e.max_followups,
      });
    }
  }, [executionLoad.data?.id, executionLoad.data?.status]);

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

  async function control(action: string) {
    await run(async () => {
      await api.post(`/api/founder-outreach/campaigns/${campaignId}/${action}`);
      executionLoad.reload();
      queueLoad.reload();
      analyticsLoad.reload();
      activityLoad.reload();
      setMessage(`Campaign ${action} completed. No email was sent unless auto-send is enabled.`);
    });
  }

  async function setAutoSend(enabled: boolean) {
    await run(async () => {
      await api.patch(`/api/founder-outreach/campaigns/${campaignId}/execution`, {
        auto_send: enabled,
      });
      executionLoad.reload();
      setMessage(
        enabled
          ? "Automatic sending enabled for this approved campaign. The scheduler may send within the configured window."
          : "Automatic sending disabled."
      );
    });
  }

  async function saveExecution() {
    await run(async () => {
      await api.patch(`/api/founder-outreach/campaigns/${campaignId}/execution`, execForm);
      executionLoad.reload();
      setMessage("Execution settings saved.");
    });
  }

  async function saveProvider() {
    await run(async () => {
      const payload: Record<string, unknown> = { ...providerForm };
      if (!payload.password) delete payload.password;
      if (!payload.client_secret) delete payload.client_secret;
      if (!payload.refresh_token) delete payload.refresh_token;
      await api.put("/api/founder-outreach/providers", payload);
      providerLoad.reload();
      setProviderForm((current) => ({
        ...current,
        password: "",
        client_secret: "",
        refresh_token: "",
        clear_password: false,
        clear_gmail_tokens: false,
      }));
      setMessage("Provider settings saved. Credentials are stored outside API responses.");
    });
  }

  async function testProvider() {
    await run(async () => {
      const result = await api.post<{ ok: boolean; message: string; provider: string }>(
        "/api/founder-outreach/providers/test"
      );
      setMessage(`${result.provider} test: ${result.ok ? "ok" : "failed"} - ${result.message}`);
    });
  }

  async function sendTestEmail() {
    await run(async () => {
      const result = await api.post<{ ok: boolean; message_id: string }>(
        "/api/founder-outreach/providers/test-email",
        { to_email: testEmail, confirm: testConfirm }
      );
      setTestConfirm(false);
      setMessage(`Provider test email accepted. Message ID: ${result.message_id || "-"}`);
    });
  }

  async function queueAction(emailId: number, action: "cancel" | "retry") {
    await run(async () => {
      await api.post(`/api/founder-outreach/emails/${emailId}/${action}`);
      queueLoad.reload();
      executionLoad.reload();
      setMessage(`Email ${action} action completed.`);
    });
  }

  async function addSuppression(domain = false) {
    await run(async () => {
      await api.post("/api/founder-outreach/suppression", {
        email: domain ? "" : suppressionEmail,
        domain: domain ? suppressionDomain : "",
        reason: "manual",
        source: "ui",
      });
      suppressionLoad.reload();
      setSuppressionEmail("");
      setSuppressionDomain("");
      setMessage("Suppression recorded.");
    });
  }

  return (
    <div>
      <PageHeader
        title="Founder campaign execution"
        subtitle="Provider, queue, pacing, suppression and analytics. Sending remains off until explicitly enabled."
      />
      <ErrorBox
        error={
          error ||
          campaignsLoad.error ||
          providerLoad.error ||
          executionLoad.error ||
          queueLoad.error ||
          analyticsLoad.error ||
          activityLoad.error ||
          suppressionLoad.error
        }
      />
      {message && <Notice>{message}</Notice>}
      <Notice tone="warn">
        Automatic sending is OFF by default and requires an approved campaign plus an approved,
        quality-checked email for each recipient. No live outreach is sent by this page except a
        provider test email explicitly requested by you.
      </Notice>

      <Card title="Campaign">
        <div className="form-grid">
          <Field label="Campaign">
            <select value={campaignId} onChange={(event) => setCampaignId(event.target.value)}>
              <option value="">Select a campaign...</option>
              {(campaignsLoad.data ?? []).map((campaign) => (
                <option key={campaign.id} value={campaign.id}>{campaign.name}</option>
              ))}
            </select>
          </Field>
        </div>
        {executionLoad.data && (
          <>
            <div className="row gap wrap" style={{ marginBottom: 12 }}>
              <Badge>{executionLoad.data.status}</Badge>
              <Badge tone={executionLoad.data.campaign_approved_at ? "good" : "warn"}>
                {executionLoad.data.campaign_approved_at ? "approved" : "needs approval"}
              </Badge>
              <Badge tone={executionLoad.data.auto_send ? "bad" : "good"}>
                auto-send {executionLoad.data.auto_send ? "on" : "off"}
              </Badge>
            </div>
            <div className="row gap wrap">
              <button className="btn" onClick={() => control("approve")} disabled={busy}>Approve</button>
              <button className="btn btn-primary" onClick={() => control("start")} disabled={busy}>Start</button>
              <button className="btn" onClick={() => control("pause")} disabled={busy}>Pause</button>
              <button className="btn" onClick={() => control("resume")} disabled={busy}>Resume</button>
              <button className="btn" onClick={() => control("stop")} disabled={busy}>Stop</button>
              <button className="btn" onClick={() => setAutoSend(!executionLoad.data!.auto_send)} disabled={busy}>
                Turn auto-send {executionLoad.data.auto_send ? "off" : "on"}
              </button>
            </div>
            <div className="form-grid">
              <Field label="Daily limit">
                <input type="number" value={execForm.daily_limit} onChange={(event) => setExecForm({ ...execForm, daily_limit: Number(event.target.value) })} />
              </Field>
              <Field label="Min interval (seconds)">
                <input type="number" value={execForm.min_interval_seconds} onChange={(event) => setExecForm({ ...execForm, min_interval_seconds: Number(event.target.value) })} />
              </Field>
              <Field label="Max interval (seconds)">
                <input type="number" value={execForm.max_interval_seconds} onChange={(event) => setExecForm({ ...execForm, max_interval_seconds: Number(event.target.value) })} />
              </Field>
              <Field label="Window start">
                <input value={execForm.send_window_start} onChange={(event) => setExecForm({ ...execForm, send_window_start: event.target.value })} />
              </Field>
              <Field label="Window end">
                <input value={execForm.send_window_end} onChange={(event) => setExecForm({ ...execForm, send_window_end: event.target.value })} />
              </Field>
              <Field label="Timezone">
                <input value={execForm.timezone} onChange={(event) => setExecForm({ ...execForm, timezone: event.target.value })} />
              </Field>
              <Field label="Max follow-ups">
                <input type="number" value={execForm.max_followups} onChange={(event) => setExecForm({ ...execForm, max_followups: Number(event.target.value) })} />
              </Field>
              <label className="row gap">
                <input type="checkbox" checked={execForm.followups_enabled} onChange={(event) => setExecForm({ ...execForm, followups_enabled: event.target.checked })} />
                Enable follow-ups (drafts still require review)
              </label>
            </div>
            <button className="btn" onClick={saveExecution} disabled={busy}>Save execution settings</button>
          </>
        )}
      </Card>

      <div className="split">
        <div>
          <Card title="Email provider">
            <div className="form-grid">
              <Field label="Provider">
                <select value={providerForm.provider} onChange={(event) => setProviderForm({ ...providerForm, provider: event.target.value })}>
                  <option value="smtp">SMTP</option>
                  <option value="gmail">Gmail OAuth</option>
                </select>
              </Field>
              <Field label="Sender name">
                <input value={providerForm.sender_name} onChange={(event) => setProviderForm({ ...providerForm, sender_name: event.target.value })} />
              </Field>
              <Field label="Sender email">
                <input value={providerForm.from_email} onChange={(event) => setProviderForm({ ...providerForm, from_email: event.target.value })} />
              </Field>
              <Field label="Reply-to">
                <input value={providerForm.reply_to} onChange={(event) => setProviderForm({ ...providerForm, reply_to: event.target.value })} />
              </Field>
              {providerForm.provider === "smtp" ? (
                <>
                  <Field label="SMTP host">
                    <input value={providerForm.smtp_host} onChange={(event) => setProviderForm({ ...providerForm, smtp_host: event.target.value })} />
                  </Field>
                  <Field label="SMTP port">
                    <input type="number" value={providerForm.smtp_port} onChange={(event) => setProviderForm({ ...providerForm, smtp_port: Number(event.target.value) })} />
                  </Field>
                  <Field label="SMTP username">
                    <input value={providerForm.smtp_username} onChange={(event) => setProviderForm({ ...providerForm, smtp_username: event.target.value })} />
                  </Field>
                  <Field label="SMTP password" hint="Stored in the local secret store; never returned by the API.">
                    <input type="password" value={providerForm.password} onChange={(event) => setProviderForm({ ...providerForm, password: event.target.value })} />
                  </Field>
                </>
              ) : (
                <>
                  <Field label="Google OAuth client ID">
                    <input value={providerForm.gmail_client_id} onChange={(event) => setProviderForm({ ...providerForm, gmail_client_id: event.target.value })} />
                  </Field>
                  <Field label="Client secret">
                    <input type="password" value={providerForm.client_secret} onChange={(event) => setProviderForm({ ...providerForm, client_secret: event.target.value })} />
                  </Field>
                  <Field label="Refresh token">
                    <input type="password" value={providerForm.refresh_token} onChange={(event) => setProviderForm({ ...providerForm, refresh_token: event.target.value })} />
                  </Field>
                </>
              )}
              <Field label="Public base URL" hint="Used for unsubscribe links.">
                <input value={providerForm.public_base_url} onChange={(event) => setProviderForm({ ...providerForm, public_base_url: event.target.value })} />
              </Field>
              <Field label="Compliance footer">
                <textarea rows={3} value={providerForm.compliance_text} onChange={(event) => setProviderForm({ ...providerForm, compliance_text: event.target.value })} />
              </Field>
            </div>
            <div className="row gap">
              <button className="btn btn-primary" onClick={saveProvider} disabled={busy}>Save provider</button>
              <button className="btn" onClick={testProvider} disabled={busy}>Test connection</button>
            </div>
            {provider && (
              <p className="muted">
                Configured: {provider.configured ? "yes" : "no"} · SMTP password: {provider.has_smtp_password ? "stored" : "not stored"} ·
                Gmail token: {provider.has_gmail_refresh_token ? "stored" : "not stored"}
              </p>
            )}
            <div className="form-grid">
              <Field label="Test email address" hint="Only this explicit action sends a test email.">
                <input value={testEmail} onChange={(event) => setTestEmail(event.target.value)} />
              </Field>
              <label className="row gap">
                <input type="checkbox" checked={testConfirm} onChange={(event) => setTestConfirm(event.target.checked)} />
                I explicitly request a provider test email
              </label>
            </div>
            <div className="row gap">
              <button className="btn" onClick={sendTestEmail} disabled={busy || !testConfirm}>Send test email</button>
              {busy && <Spinner />}
            </div>
          </Card>

          <Card title="Sending queue">
            {queueLoad.loading && <Spinner />}
            {(queueLoad.data ?? []).map((item) => (
              <div className="row gap" key={item.id} style={{ justifyContent: "space-between", borderBottom: "1px solid #eee", padding: "8px 0" }}>
                <div>
                  <strong>{item.recipient_name || item.recipient_email}</strong>
                  <div className="muted">{item.subject}</div>
                  {item.error && <div className="muted">{item.error}</div>}
                </div>
                <div className="row gap">
                  <Badge>{item.status}</Badge>
                  {item.delivery_uncertain && <Badge tone="bad">uncertain</Badge>}
                  <span className="muted">attempts {item.attempt_count}</span>
                  {!["sent", "cancelled", "bounced", "replied"].includes(item.status) && (
                    <button className="btn" onClick={() => queueAction(item.id, "cancel")} disabled={busy}>Cancel</button>
                  )}
                  {item.status === "failed" && !item.delivery_uncertain && (
                    <button className="btn" onClick={() => queueAction(item.id, "retry")} disabled={busy}>Retry</button>
                  )}
                </div>
              </div>
            ))}
          </Card>

          <Card title="Contact suppression">
            <div className="form-grid">
              <Field label="Email">
                <input value={suppressionEmail} onChange={(event) => setSuppressionEmail(event.target.value)} />
              </Field>
              <Field label="Domain">
                <input value={suppressionDomain} onChange={(event) => setSuppressionDomain(event.target.value)} />
              </Field>
            </div>
            <div className="row gap">
              <button className="btn" onClick={() => addSuppression(false)} disabled={busy}>Suppress email</button>
              <button className="btn" onClick={() => addSuppression(true)} disabled={busy}>Suppress domain</button>
            </div>
            {(suppressionLoad.data ?? []).map((row) => (
              <div className="row gap" key={row.id} style={{ justifyContent: "space-between" }}>
                <span>{row.email || row.domain}</span>
                <Badge tone={row.active ? "bad" : "neutral"}>{row.reason}</Badge>
              </div>
            ))}
          </Card>
        </div>

        <div>
          <Card title="Analytics">
            {analyticsLoad.data ? (
              <>
                {Object.entries(analyticsLoad.data.counts).map(([key, value]) => (
                  <div className="row" key={key} style={{ justifyContent: "space-between" }}>
                    <span>{key.replaceAll("_", " ")}</span>
                    <strong>{value}</strong>
                  </div>
                ))}
                <p className="muted">{analyticsLoad.data.delivery_note}</p>
              </>
            ) : <Spinner />}
          </Card>
          <Card title="Campaign activity">
            {(activityLoad.data ?? []).map((item) => (
              <div key={item.id} style={{ marginBottom: 8 }}>
                <strong>{item.event}</strong>
                <div className="muted">{item.message}</div>
              </div>
            ))}
          </Card>
        </div>
      </div>
    </div>
  );
}
