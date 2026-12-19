# Windows setup

Tested target: Windows 10/11, Python 3.11+ (3.13 works), Node.js 20+, Chromium via Playwright,
optional Ollama.

## 1. Prerequisites

```powershell
python --version        # 3.11 or newer
node --version          # 20 or newer
npm --version
git --version           # optional
```

Install missing pieces from python.org and nodejs.org. Use a native Windows terminal
(PowerShell). No WSL, Docker, Redis or external services are required.

## 2. Install the backend

```powershell
cd C:\Users\zamok\AUTOAPPLY
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

If PowerShell blocks activation:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

You can skip activation and call `.\.venv\Scripts\python.exe` explicitly instead.

## 3. Install the Chromium browser

```powershell
python -m playwright install chromium
```

This downloads a separate Chromium build used only by the controlled application browser.
If your network blocks the download, browser-assistance tests skip and that feature reports a
clear error until the browser is installed.

## 4. Build the frontend

```powershell
cd app\frontend
npm install
npm run build
cd ..\..
```

`npm run build` produces `app/frontend/dist`, which FastAPI serves automatically.

## 5. Configure

Optional: copy the environment template.

```powershell
Copy-Item .env.example .env
notepad .env
```

Defaults:

- API at `127.0.0.1:8000` (loopback only)
- SQLite at `data/autoapply.db`
- scheduler on (checks saved job URLs every 6 hours)
- remote AI allowed, local-only mode off
- upload limit 10 MB

Change `AUTOAPPLY_LOCAL_ONLY=true` to guarantee no remote model calls.

## 6. Run

```powershell
.\.venv\Scripts\python.exe run.py
```

Open <http://127.0.0.1:8000>. Interactive API docs: <http://127.0.0.1:8000/docs>.

Stop with `Ctrl+C`. Your data persists under `data/`.

## 7. Development mode (optional)

```powershell
# Terminal 1
.\.venv\Scripts\python.exe run.py

# Terminal 2
cd app\frontend
npm run dev
```

Open <http://localhost:5173>; Vite proxies `/api` to `127.0.0.1:8000`.

## 8. Optional local AI with Ollama

```powershell
# Install Ollama from ollama.com, then:
ollama pull <model-name>
ollama serve
```

In the app: **AI providers → Add provider**

```
Type:      Ollama (local)
Name:      Ollama - local
Base URL:  http://localhost:11434/v1
Model:     <model-name you pulled>
API key:   ollama
Local:     yes
```

Click **Test**. Then set it as default and optionally per task. Choose model size/quantisation
that fits 6 GB VRAM or allow CPU offload in Ollama — the app makes no assumptions.

## 9. Optional OpenCode Go subscription

If you already subscribe to OpenCode Go:

1. Copy the API key from the OpenCode Console.
2. **AI providers → Add provider → OpenCode Go (subscription)**.
3. Leave the auto-filled base URL `https://opencode.ai/inference/go/v1`; enter a Go model
   such as `deepseek-v4.1-flash` or `kimi-k3`, and paste the token.
4. Save, **Test**, then set it as default or per task.

AutoApply adds the required `x-opencode-session` header automatically for Go endpoints.
Do not use `/inference/openai` with a Go token. Free variants are generally OpenCode-client
only; use a Go model. Subscription limits and OpenCode's terms apply.

## 10. Optional email outreach setup

Outreach sends from your own mailbox over SMTP. No extra service is required.

1. Create an app password with your email provider (Gmail/Outlook require this; normal login
   passwords are usually rejected).
2. Open **Outreach → SMTP mailbox**.
3. Enter host (e.g. `smtp.gmail.com`), port (`587` for STARTTLS or `465` for SSL), username,
   From email, From name, and the app password.
4. Tick exactly one of STARTTLS/SSL, set a daily limit, save, then **Test connection**.
5. Add a founder/HR contact manually, or scan a job's public page for visible emails.
6. Generate a draft, resolve any flags, **Approve**, then tick the box and type `SEND`.

The password is stored in Windows Credential Manager when available. AutoApply never sends
automatically and keeps a local send record.

## 11. Verify the installation

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: 187 passed (browser tests may skip if Chromium is unavailable).

Manual smoke test:

1. Open the dashboard.
2. Profile → import or fill details → tick confirmation → **Verify profile**.
3. Discovery → **Create from resume** → **Run now** (public feeds) and open the LinkedIn
   search link for manual finds.
4. Startups → **Refresh funding news** → **Watch + import jobs** for one company.
5. Jobs → analyze a role → inspect evidence, gaps and unknowns.
6. Documents → generate → review grounding notes → approve.
7. Browser → open → fill → solve any CAPTCHA yourself → recheck → type `SUBMIT`.
8. Outreach → add a contact → generate → approve → type `SEND` (only if SMTP is configured).

## 12. Backups and reset

- **Backup:** stop the server, copy the whole `data/` folder (database, documents,
  screenshots, browser profile, secrets).
- **Reset candidate data:** System & logs → **Delete local data** (type `DELETE`).
- **Full reset:** stop the server and delete `data/`. Providers and keys are gone with it.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `python` not found | Install Python 3.11+ and tick "Add python.exe to PATH", or use `py -3.11` |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call the venv python directly |
| `playwright: Executable doesn't exist` | `python -m playwright install chromium` |
| Browser window does not open | Set `headed: true` in the UI; check antivirus/remote-session restrictions |
| `Port 8000 already in use` | Change `AUTOAPPLY_PORT` in `.env` or stop the other process |
| Frontend shows API errors | Ensure the backend runs on 8000; rebuild `dist`; check `/api/health` |
| `database is locked` | Close other app instances; avoid running two servers against the same file |
| Provider test fails with 401 | Re-enter the API key; keys are write-only |
| OpenRouter 429 | Rate limit from the free tier; lower request frequency or use another provider |
| Ollama connection refused | Start `ollama serve`; confirm the base URL ends with `/v1` |
| CAPTCHA stops submission | Complete it in the open browser, then click **I solved it / recheck** |
| Keyring prompt/unavailable | A gitignored `data/secrets.json` fallback is used; delete it to reset keys |
| Windows Defender flags the controlled browser | It is the Playwright Chromium build; allow it for the project |
| Alembic upgrade fails on an existing DB | Run `alembic stamp head` once, or use the auto-create path |

## Uninstall

1. Stop the server.
2. Delete the project folder (or just `.venv`, `node_modules`, `data`).
3. Optionally remove the Playwright browser cache: `%LOCALAPPDATA%\ms-playwright`.
4. Remove stored keys: delete `data/secrets.json` and/or the Windows Credential Manager
   entries under service `autoapply-ai-provider`.


