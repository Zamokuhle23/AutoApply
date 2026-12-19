import { FormEvent, useEffect, useState } from "react";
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
import type { AppSettings, Provider } from "../types";

const TASKS: Array<[string, string]> = [
  ["job_extraction", "Job description extraction"],
  ["job_fit", "Job-fit explanation"],
  ["cv_tailoring", "CV tailoring"],
  ["cover_letter", "Cover letter writing"],
  ["application_answers", "Application answer drafting"],
  ["profile_extraction", "CV/profile import extraction"],
  ["email_classification", "Email classification (future)"],
  ["browser_field_mapping", "Browser field mapping"],
  ["founder_research", "Founder research extraction"],
  ["founder_opportunity", "Founder opportunity matching"],
  ["founder_email", "Founder email generation"],
  ["founder_email_quality", "Founder email quality evaluation"],
  ["founder_followup", "Founder follow-up generation"],
];

const KINDS: Array<[string, string]> = [
  ["openai_compatible", "OpenAI-compatible endpoint (OpenRouter, proxy, LM Studio…)"],
  ["opencode_go", "OpenCode Go (subscription, OpenAI-compatible)"],
  ["ollama", "Ollama (local OpenAI-compatible)"],
  ["anthropic", "Anthropic Claude (native SDK)"],
  ["demo", "Demo (offline, no model)"],
];

type FormState = {
  name: string;
  kind: string;
  base_url: string;
  model: string;
  api_key: string;
  is_local: boolean;
  timeout: number;
  temperature: number;
  max_tokens: string;
};

const EMPTY_FORM: FormState = {
  name: "",
  kind: "openai_compatible",
  base_url: "",
  model: "",
  api_key: "",
  is_local: false,
  timeout: 60,
  temperature: 0.2,
  max_tokens: "",
};

export default function Providers() {
  const providersLoad = useLoad(() => api.get<Provider[]>("/api/providers"), []);
  const settingsLoad = useLoad(() => api.get<AppSettings>("/api/settings"), []);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [routing, setRouting] = useState<AppSettings["routing"] | null>(null);
  const [weights, setWeights] = useState<Record<string, number>>({});
  const [localOnly, setLocalOnly] = useState(false);

  useEffect(() => {
    if (settingsLoad.data) {
      setRouting(settingsLoad.data.routing);
      setWeights(settingsLoad.data.scoring_weights);
      setLocalOnly(settingsLoad.data.local_only);
    }
  }, [settingsLoad.data]);

  const providers = providersLoad.data ?? [];

  function nameOf(providerId: number | null | undefined): string {
    if (!providerId) return "Not configured";
    return providers.find((provider) => provider.id === providerId)?.name ?? `#${providerId}`;
  }

  function startEdit(provider: Provider) {
    setEditingId(provider.id);
    setForm({
      name: provider.name,
      kind: provider.kind,
      base_url: provider.base_url,
      model: provider.model,
      api_key: "",
      is_local: provider.is_local,
      timeout: provider.timeout,
      temperature: provider.temperature,
      max_tokens: provider.max_tokens ? String(provider.max_tokens) : "",
    });
    setMessage(null);
    setError(null);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    const payload: Record<string, unknown> = {
      name: form.name,
      kind: form.kind,
      base_url: form.base_url,
      model: form.model,
      is_local: form.is_local,
      timeout: Number(form.timeout),
      temperature: Number(form.temperature),
    };
    if (form.max_tokens) payload.max_tokens = Number(form.max_tokens);
    if (form.api_key) payload.api_key = form.api_key;
    try {
      if (editingId) {
        await api.put(`/api/providers/${editingId}`, payload);
        setMessage("Provider updated. Test the connection to confirm it works.");
      } else {
        await api.post("/api/providers", payload);
        setMessage("Provider added. Test the connection before using it.");
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      providersLoad.reload();
      settingsLoad.reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function test(provider: Provider) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await api.post<{ ok: boolean; latency_ms: number | null; message: string }>(
        `/api/providers/${provider.id}/test`
      );
      setMessage(
        `${provider.name}: ${result.ok ? "connection ok" : "failed"}` +
          (result.latency_ms != null ? ` (${Math.round(result.latency_ms)} ms)` : "") +
          ` — ${result.message}`
      );
      providersLoad.reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove(provider: Provider) {
    if (!window.confirm(`Delete provider "${provider.name}" and its stored API key?`)) return;
    setBusy(true);
    setError(null);
    try {
      await api.del(`/api/providers/${provider.id}`);
      providersLoad.reload();
      settingsLoad.reload();
      setMessage("Provider deleted.");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function saveRouting() {
    if (!routing) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await api.put<AppSettings>("/api/settings", {
        routing,
        scoring_weights: weights,
        local_only: localOnly,
      });
      setRouting(result.routing);
      setWeights(result.scoring_weights);
      setMessage(
        `Routing saved.${result.local_only ? " Local-only mode is ON: remote providers will be refused." : ""}`
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="AI providers"
        subtitle="One stable interface, many providers. Business logic never depends on a specific vendor or model."
        actions={
          <button className="btn" onClick={providersLoad.reload} disabled={busy}>
            Refresh
          </button>
        }
      />
      <ErrorBox error={error || providersLoad.error || settingsLoad.error} />
      {message && <Notice>{message}</Notice>}

      <Card title="Configured providers">
        {providersLoad.loading && !providers.length ? (
          <Spinner />
        ) : !providers.length ? (
          <Empty title="No providers configured">
            Add a local Ollama endpoint, an OpenRouter/OpenAI-compatible endpoint, or Claude.
          </Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Type</th>
                <th>Model</th>
                <th>Privacy</th>
                <th>Key</th>
                <th>Last test</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((provider) => (
                <tr key={provider.id}>
                  <td>
                    <strong>{provider.name}</strong>
                    <div className="muted small truncate">{provider.base_url || "local"}</div>
                  </td>
                  <td className="small">{provider.kind.replaceAll("_", " ")}</td>
                  <td className="small">{provider.model || "—"}</td>
                  <td>
                    {provider.is_local ? (
                      <Badge tone="good">Local</Badge>
                    ) : (
                      <Badge tone="warn">Remote</Badge>
                    )}
                  </td>
                  <td className="small">{provider.has_api_key ? "stored" : "none"}</td>
                  <td className="small">
                    {provider.last_test && Object.keys(provider.last_test).length ? (
                      <>
                        {provider.last_test.ok ? (
                          <Badge tone="good">ok</Badge>
                        ) : (
                          <Badge tone="bad">failed</Badge>
                        )}
                        <div className="muted small">
                          {String(provider.last_test.checked_at ?? "") &&
                            formatDate(String(provider.last_test.checked_at))}
                        </div>
                      </>
                    ) : (
                      <span className="muted">never</span>
                    )}
                  </td>
                  <td>
                    <div className="row gap wrap">
                      <button className="btn btn-small" onClick={() => test(provider)} disabled={busy}>
                        Test
                      </button>
                      <button className="btn btn-small" onClick={() => startEdit(provider)}>
                        Edit
                      </button>
                      <button
                        className="btn btn-small btn-danger"
                        onClick={() => remove(provider)}
                        disabled={busy}
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <div className="split">
        <Card title={editingId ? `Edit provider #${editingId}` : "Add provider"}>
          <form onSubmit={submit}>
            <div className="form-grid">
              <Field label="Display name" hint="e.g. Ollama - local Qwen">
                <input
                  value={form.name}
                  onChange={(event) => setForm({ ...form, name: event.target.value })}
                  required
                />
              </Field>
              <Field label="Provider type">
                <select
                  value={form.kind}
                  onChange={(event) => {
                    const kind = event.target.value;
                    const defaults: Record<string, string> = {
                      opencode_go: "https://opencode.ai/inference/go/v1",
                      ollama: "http://localhost:11434/v1",
                    };
                    setForm({
                      ...form,
                      kind,
                      base_url: defaults[kind] ?? form.base_url,
                      is_local: kind === "ollama" || kind === "demo",
                    });
                  }}
                >
                  {KINDS.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Base URL"
                hint={
                  form.kind === "opencode_go"
                    ? "Defaults to https://opencode.ai/inference/go/v1. Do not add /chat/completions."
                    : "OpenAI-compatible: …/v1. Ollama: http://localhost:11434/v1"
                }
              >
                <input
                  value={form.base_url}
                  onChange={(event) => setForm({ ...form, base_url: event.target.value })}
                  placeholder="https://openrouter.ai/api/v1"
                />
              </Field>
              <Field
                label="Model ID"
                hint={
                  form.kind === "opencode_go"
                    ? "Use a Go model ID, e.g. deepseek-v4.1-flash or kimi-k3."
                    : "Never hard-coded: enter the exact model ID."
                }
              >
                <input
                  value={form.model}
                  onChange={(event) => setForm({ ...form, model: event.target.value })}
                  placeholder={
                    form.kind === "opencode_go" ? "deepseek-v4.1-flash" : "vendor/model-name"
                  }
                />
              </Field>
              <Field label={editingId ? "API key (leave blank to keep)" : "API key (optional for local)"}>
                <input
                  type="password"
                  value={form.api_key}
                  onChange={(event) => setForm({ ...form, api_key: event.target.value })}
                  autoComplete="off"
                />
              </Field>
              <Field label="Timeout (seconds)">
                <input
                  type="number"
                  value={form.timeout}
                  onChange={(event) => setForm({ ...form, timeout: Number(event.target.value) })}
                />
              </Field>
              <Field label="Temperature">
                <input
                  type="number"
                  step="0.1"
                  value={form.temperature}
                  onChange={(event) => setForm({ ...form, temperature: Number(event.target.value) })}
                />
              </Field>
              <Field label="Max output tokens" hint="Optional; blank uses provider default.">
                <input
                  value={form.max_tokens}
                  onChange={(event) => setForm({ ...form, max_tokens: event.target.value })}
                />
              </Field>
            </div>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={form.is_local}
                onChange={(event) => setForm({ ...form, is_local: event.target.checked })}
              />
              This endpoint is local (no candidate data leaves the machine).
            </label>
            <div className="row gap">
              <button className="btn btn-primary" disabled={busy}>
                {editingId ? "Save changes" : "Add provider"}
              </button>
              {editingId && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setEditingId(null);
                    setForm(EMPTY_FORM);
                  }}
                >
                  Cancel
                </button>
              )}
            </div>
          </form>
          <p className="help" style={{ marginTop: 10 }}>
            Keys are stored in the OS keyring when available, otherwise in a local file excluded
            from Git. They are never returned to this page after saving.
          </p>
          {form.kind === "opencode_go" && (
            <p className="help">
              Paste the same token used in your curl. AutoApply tests the OpenAI-compatible
              chat endpoint. The /zen/go lane gets a stable <code>x-opencode-session</code>
              header automatically; the /inference/openai lane needs only the bearer token.
              Subscription limits and OpenCode’s terms apply.
            </p>
          )}
        </Card>

        <div>
          <Card title="Routing">
            {!routing ? (
              <Spinner />
            ) : (
              <>
                <Field label="Default provider">
                  <select
                    value={routing.default_provider_id ?? ""}
                    onChange={(event) =>
                      setRouting({
                        ...routing,
                        default_provider_id: event.target.value ? Number(event.target.value) : null,
                      })
                    }
                  >
                    <option value="">Not configured</option>
                    {providers.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.name}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field
                  label="Fallback provider"
                  hint="Explicit and logged. Never silent; each fallback is recorded in activity."
                >
                  <select
                    value={routing.fallback_provider_id ?? ""}
                    onChange={(event) =>
                      setRouting({
                        ...routing,
                        fallback_provider_id: event.target.value ? Number(event.target.value) : null,
                      })
                    }
                  >
                    <option value="">No fallback (fail visibly)</option>
                    {providers.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.name}
                      </option>
                    ))}
                  </select>
                </Field>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={localOnly}
                    onChange={(event) => setLocalOnly(event.target.checked)}
                  />
                  Local-only mode (block every remote AI call, even if routed)
                </label>
                <div className="divider" />
                <h3>Per-task providers</h3>
                {TASKS.map(([task, label]) => (
                  <Field label={label} key={task}>
                    <select
                      value={routing.task_providers[task] ?? ""}
                      onChange={(event) =>
                        setRouting({
                          ...routing,
                          task_providers: {
                            ...routing.task_providers,
                            [task]: event.target.value ? Number(event.target.value) : null,
                          },
                        })
                      }
                    >
                      <option value="">Use default ({nameOf(routing.default_provider_id)})</option>
                      {providers.map((provider) => (
                        <option key={provider.id} value={provider.id}>
                          {provider.name}
                        </option>
                      ))}
                    </select>
                  </Field>
                ))}
                <button className="btn btn-primary" onClick={saveRouting} disabled={busy}>
                  Save routing
                </button>
                <p className="help" style={{ marginTop: 8 }}>
                  Remote providers receive candidate profile data when used. Local-only mode guarantees
                  no remote call is made.
                </p>
              </>
            )}
          </Card>

          <Card title="Scoring weights">
            <p className="help">Scores are estimates. Weights are normalised when saved.</p>
            {Object.entries(weights).map(([key, value]) => (
              <Field label={key} key={key}>
                <input
                  type="number"
                  step="0.05"
                  min="0"
                  max="1"
                  value={value}
                  onChange={(event) =>
                    setWeights({ ...weights, [key]: Number(event.target.value) })
                  }
                />
              </Field>
            ))}
            <button className="btn" onClick={saveRouting} disabled={busy}>
              Save weights
            </button>
          </Card>
        </div>
      </div>
    </div>
  );
}
