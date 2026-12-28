# Live GitHub CI/CD & Branch Protection Validation

- **Status:** **BLOCKED** (by sandbox outbound network isolation; NOT simulated)
- **Evidence Observed:**
  - `backend/cscore-engine/.env` has `GITHUB_APP_ID`, `GITHUB_WEBHOOK_SECRET`, `GITHUB_PRIVATE_KEY_PATH`, `CSCORE_CENTRAL_WORKFLOW_REPO`, `CSCORE_CENTRAL_WORKFLOW_FILE`, and `CSCORE_RUNNER_CALLBACK_SECRET` configured.
  - SQLite `repos` table contains active test fork `tharangajw/spring-petclinic-microservices` (`installation_id = 169315343`, `is_active = 1`).
  - Live read-only call `gh_get(169315343, '/repos/tharangajw/spring-petclinic-microservices')` failed with `ConnectionError` (`NameResolutionError` for `api.github.com`) because the execution sandbox has no outbound internet access.
- **Branch Protection Prerequisite:**
  - Automated inspection of GitHub branch protection rulesets is blocked by the same network boundary.
  - In GitHub repository settings (`Settings → Branches → Branch protection rules` or `Rulesets` on `main`), **`C-Score`** must be added to **Require status checks to pass before merging** so `HIGH_RISK` (`failure`) and `INCOMPLETE` (`failure`) block merges on GitHub.
- **Manual Execution Runbook (Outside Sandbox):**
  1. Start the backend (`uvicorn app.main:app --port 8000`) and expose `/webhook/github` to GitHub (or trigger against `tharangajw/spring-petclinic-microservices`).
  2. Open a controlled PR on `tharangajw/spring-petclinic-microservices` (or a test fork with OpenAPI + Compose + runner enabled) for Scenarios A (`LOW_RISK`), B (`HIGH_RISK`), C (`INCOMPLETE`), and D (push a second commit to verify Check Run update & idempotency).
  3. Confirm the `C-Score` Check Run concludes `success` for Scenario A and `failure` for Scenarios B and C.
