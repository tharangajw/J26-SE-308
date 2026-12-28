# Local Live GitHub Test Runbook (Windows PowerShell)

## 1. Verified Configuration & Endpoints (From Source Code)
- **FastAPI Entrypoint:** `app.main:app` ([main.py](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/main.py))
- **Startup Command:** `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- **Webhook Endpoint:** `POST /webhook/github` ([webhook.py:23](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/github/webhook.py#L23))
- **Health Endpoint:** `GET /health` ([routes.py:25](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/api/routes.py#L25))
- **Manual Scoring Endpoint:** `POST /score` ([routes.py:30](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/api/routes.py#L30))
- **Runner Callback Endpoints:**
  - `POST /api/phase3/runner/progress` ([telemetry.py:442](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/api/telemetry.py#L442))
  - `POST /api/phase3/runner/complete` ([telemetry.py:466](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/api/telemetry.py#L466))
- **GitHub Check Run Name:** `C-Score` ([checks.py:177](file:///E:/Research%204th%20year/J26-SE-308/backend/cscore-engine/app/github/checks.py#L177))

## 2. Required Environment Variable Names (Values Stored in `.env`, Never Printed)
- `GITHUB_APP_ID`
- `GITHUB_WEBHOOK_SECRET`
- `GITHUB_PRIVATE_KEY_PATH`
- `CSCORE_THRESHOLD` (`40.5`)
- `CSCORE_RUNNER_PHASE3_ENABLED`
- `CSCORE_CENTRAL_WORKFLOW_REPO`
- `CSCORE_CENTRAL_WORKFLOW_FILE` (`cscore-runner-phase3.yml`)
- `CSCORE_CENTRAL_WORKFLOW_REF` (`main`)
- `CSCORE_RUNNER_CALLBACK_SECRET`

## 3. Required GitHub App Permissions & Events
- **Repository Permissions:** `Checks: Read & write`, `Contents: Read-only`, `Metadata: Read-only`, `Pull requests: Read & write`, `Actions: Read & write` (if runner dispatch enabled).
- **Subscribed Webhook Events:** `pull_request` (`opened`, `synchronize`, `reopened`), `installation`, `installation_repositories`, `workflow_run` (`completed`).

## 4. Windows PowerShell Startup & Tunnel Procedure
Terminal 1 — Start Backend:
```powershell
cd "E:\Research 4th year\J26-SE-308\backend\cscore-engine"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Terminal 2 — Start Tunnel (choose one):
```powershell
# Option A: Cloudflare Tunnel (no static domain required for quick test)
cloudflared tunnel --url http://127.0.0.1:8000

# Option B: ngrok
ngrok http 8000
```
Set your GitHub App **Webhook URL** to `<tunnel-https-url>/webhook/github`.

Terminal 3 — Start Frontend (optional UI inspection):
```powershell
cd "E:\Research 4th year\J26-SE-308\frontend"
npm run dev
```

## 5. Live Test Scenarios (On Authorized Test Fork Only)
1. **Scenario A (`LOW_RISK`):** PR on a service with OpenAPI spec + Compose/K8s + runner telemetry (`error_rate_pct=0`, `pod_restarts=0`) → Check `C-Score` concludes `success`.
2. **Scenario B (`HIGH_RISK`):** PR introducing a breaking OpenAPI change with a Compose consumer (`blast_radius > 0`) → Check `C-Score` concludes `failure` + PR comment explains driver.
3. **Scenario C (`INCOMPLETE`):** PR on a service missing OpenAPI or runtime telemetry (e.g., PetClinic without runner) → Check `C-Score` concludes `failure` (never `neutral` or `success`).
4. **Scenario D (Idempotency):** Push a second commit to an open PR → `find_existing_check(..., name="C-Score")` / new head SHA Check Run updates cleanly without stale cross-commit cache reuse.

## 6. Sandbox Status
- In this workspace sandbox, outbound network access to `api.github.com` is blocked (`NameResolutionError`), so live GitHub PR execution is **BLOCKED** here and must be run in the user's local PowerShell terminals above.
