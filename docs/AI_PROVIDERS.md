# Configuring AI providers

All providers are optional. Without one, AutoApply still extracts requirements, scores fit,
drafts documents and maps browser fields using deterministic logic. AI improves nuance and
writing quality.

Open **AI providers** in the UI. API keys are written to the OS keyring when available
(Windows Credential Manager) and otherwise to `data/secrets.json` (gitignored, user-only
permissions). Keys are never returned to the browser after saving.

## Provider types

### 1. OpenAI-compatible endpoint

Use for OpenRouter, LM Studio, vLLM, text-generation-webui, OpenAI itself, corporate
gateways, or any server implementing `POST /v1/chat/completions`.

| Field | Value |
| --- | --- |
| Base URL | e.g. `https://openrouter.ai/api/v1` |
| Model ID | exactly as the service names it, e.g. `vendor/model-name` |
| API key | required by most hosted services; placeholder for local servers |
| Local | tick only if the endpoint runs on your machine |

Example — OpenRouter (free or paid model chosen by you):

```
Type:      OpenAI-compatible
Name:      OpenRouter
Base URL:  https://openrouter.ai/api/v1
Model:     <model-id-from-openrouter>
API key:   <your key>
Local:     no
```

Free models change and may be rate-limited; the app surfaces HTTP 429 clearly and does not
hammer the endpoint. Pick the model yourself — nothing is hard-coded.

Example — LM Studio/local server:

```
Base URL:  http://localhost:1234/v1
API key:   not-needed        (placeholder is acceptable)
Model:     <loaded model id>
Local:     yes
```

Optional settings: request timeout, temperature, maximum output tokens, context window
metadata, custom headers. Custom headers are stored with the provider row (not as secrets).

### 2. Ollama (local)

Ollama exposes an OpenAI-compatible endpoint. The adapter defaults to
`http://localhost:11434/v1` and a placeholder `ollama` key, and is always treated as local.

```powershell
ollama pull <model-name>
ollama serve     # normally already running
```

```
Type:      Ollama (local)
Name:      Ollama - local
Base URL:  http://localhost:11434/v1
Model:     <model-name>
API key:   ollama        (placeholder; never sent to a cloud)
```

6 GB VRAM is not assumed to fit large models. Choose a quantisation/context size that works
for your machine; this is a provider-side concern, not an application assumption. CPU offload
is configured in Ollama, not here.

### 3. Anthropic Claude (native)

Claude's native API is not OpenAI-compatible. This adapter uses the official Anthropic SDK
with tool-use for structured output.

```
Type:      Anthropic Claude (native)
Name:      Claude - Sonnet
Base URL:  (leave blank for api.anthropic.com)
Model:     <claude-model-id>
API key:   <your key>
Local:     no
```

If you route Claude through an OpenAI-compatible gateway instead, configure that gateway as
an OpenAI-compatible provider.

### 4. OpenCode Go (paid subscription)

OpenCode Go is an optional subscription ($10/month, plus higher tiers) that exposes
coding-focused models through OpenAI-compatible and Anthropic-compatible APIs. This app uses
the OpenAI Chat Completions lane.

```
Type:      OpenCode Go (subscription)
Name:      OpenCode Go
Base URL:  https://opencode.ai/inference/go/v1   (auto-filled)
Model:     deepseek-v4.1-flash | kimi-k3 | glm-5.3-flash | ...
API key:   <Go token from the OpenCode Console>
Local:     no
```

- Go subscriptions cover requests to the **Go provider** endpoints
  (`/inference/go/v1` or `/zen/go/v1`), not `/inference/openai/v1`. Using the
  pay-as-you-go endpoint with a Go token returns 402 insufficient balance.
- Go requires a stable `x-opencode-session` header; the dedicated provider adds one
  automatically. Do not put `/chat/completions` in the Base URL.
- Free model variants (e.g. `deepseek-v4.1-flash-free`) are generally restricted to the
  OpenCode client. From AutoApply they return a free-usage-limit error; use a Go model.
- Use a model served on the **Chat Completions** endpoint. Some OpenCode models are only
  available through Anthropic Messages or OpenAI Responses and will not work with this
  adapter; the Console model table shows the native API per model.
- Test the connection after saving. Subscription usage limits and OpenCode's acceptable-use
  rules apply. Go is designed for coding-agent traffic and is monitored for abuse; using it
  from a general application is at your own risk.
- This is **not a free API**. The free OpenCode models generally require the OpenCode client
  and are not a substitute here. For free remote inference use OpenRouter `:free` or the
  Gemini free tier.

### 5. Demo (offline)

A deterministic no-network provider for exploring routing and the UI. It returns placeholder
text/empty structured values and must not be used for real tailoring. Local by definition.

## Routing

Two levels:

- **Default provider** — used by any task without an override.
- **Per-task provider** — `job_extraction`, `job_fit`, `cv_tailoring`, `cover_letter`,
  `application_answers`, `profile_extraction`, `outreach_email`,
  `email_classification` (future), `browser_field_mapping`.

Typical split: a strong model for writing (CV, cover letter, founder email), a cheap/local
model for extraction, and heuristics for bulk analysis (`Analyze all` defaults to
deterministic scoring without AI). The outreach task receives your verified profile, the job
summary and the contact name/role — never SMTP credentials.

## Fallback (explicit)

Set a fallback provider to recover from transient failures (timeouts/5xx/rate limits after
the primary fails). Each fallback:

- is announced in the UI activity log (`provider_fallback`) with primary/fallback names and
  whether each is local or remote;
- never happens silently, and never switches from local to cloud behind your back.

Leave fallback unset to fail visibly instead.

## Local-only mode

Toggle **Local-only mode** in Settings/routing. The router refuses any remote provider
*before* constructing it, so no candidate data leaves the machine. Local providers (Ollama,
demo, endpoints marked local or on loopback), continue to work. The same protection exists
in configuration with `AUTOAPPLY_LOCAL_ONLY=true` and
`AUTOAPPLY_ALLOW_REMOTE_AI=false`.

## Reliability behaviour

| Situation | Behaviour |
| --- | --- |
| HTTP 429 rate limit | No endless retry; clear message, optional explicit fallback |
| Timeout / 5xx / connection error | One bounded retry with backoff, then error (or fallback) |
| 401/403 | Fail fast, ask you to fix the key; no retry |
| Model/endpoint 404 | Fail fast, check model ID/base URL |
| Context window exceeded | Clear error; no truncation of private data without telling you |
| Response format unsupported | Retry as plain JSON with an explicit schema instruction |
| Invalid/missing JSON | One repair attempt with the validation error, then a useful failure |
| Empty response | Treated as an error, not as success |

## Testing a provider

Click **Test** on the provider row. The app performs a minimal request, records latency and
message, and shows the result on the dashboard. A local-only policy that blocks the provider
is reported as a failed test rather than silently ignored.

## Usage and errors

The dashboard shows the current default provider, model, locality and last test. System &
logs shows extraction/generation fallbacks, provider failures and routing events. Request
token usage is only available when a provider returns it; there is no universal accounting
across vendors.

## Security notes

- Never paste keys into job descriptions or prompts.
- Keys are redacted from logs and excluded from exports.
- Deleting a provider deletes its stored secret reference and removes it from routing.
- Prefer local models for maximum privacy, or enable local-only mode.
