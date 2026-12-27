# C-Score Engine — Final Independent Technical Audit

**Research Title:** Tri-Phase CI/CD Architectural and Runtime Risk Gatekeeper  
**Repository:** `E:\Research 4th year\J26-SE-308\backend\cscore-engine`  
**Audit Date:** 2026-12-24  
**Branch:** `bugfix/ci-cd-aware-system`

---

## 1. Verified Architecture
The C-Score Engine is a single-process FastAPI application (`app/main.py`) backed by SQLite (`app/core/db.py`, WAL mode) and pre-trained `MinMaxScaler` + `XGBClassifier` artifacts (`models/`).  
Verified execution path for Pull Requests:
1. `POST /webhook/github` (`app/github/webhook.py`) validates HMAC-SHA256 (`GITHUB_WEBHOOK_SECRET`, fails closed if unset) and queues `run_pipeline()` in FastAPI `BackgroundTasks`.
2. `run_pipeline()` (`app/services/pipeline.py`) creates a GitHub Check, runs `discover_services()` and `collect_repo_history()` **once per PR**, and loops over changed services via `analyze_service()`.
3. **Phase 1** (`app/phases/phase1.py`): Computes 30-day commit frequency, co-deploy rate, advisory & ML coupling indices, and pairwise Jaccard similarity.
4. **Phase 2** (`app/phases/phase2.py`): Runs `oasdiff breaking --format json` on base vs. head OpenAPI specs, discovers Compose dependencies ephemerally at `head_sha` (`persist=False`), and computes cycle-safe BFS direct/transitive blast radius.
5. **Phase 3** (`app/phases/phase3.py`): Always executes (never skipped on Phase 2 breaking changes or exceptions). Downloads the PR tarball, extracts `{service}/`, and runs either `_run_docker_ephemeral_sandbox()` or `_probe_extracted_service()` (static regex fallback, never marked `instrumented_runtime`).
6. **Scoring & Governance** (`app/ml/scorer.py`): Scales the 10 `MODEL_FEATURES` via `pd.DataFrame` + `MinMaxScaler`, computes `ml_cscore`, `ml_decision`, and `log_odds_margin` SHAP contributions, then applies deterministic Phase 2/3 governance overrides.
7. **Fail-Closed Gate & Feedback** (`pipeline.py`, `checks.py`): Incomplete Phase 2 contract evidence (`spec_deleted`, `invalid`, `fetch_error`, `comparison_error`), incomplete Phase 3 evidence (`evidence_complete != True`), or unhandled engine exceptions fail closed to GitHub Check `conclusion="failure"` (with sanitized error summaries), blocking merge when `"C-Score"` is configured as a required check in Branch Protection. Ambiguous `create_check()` failures reconcile active Check Runs via `find_existing_check()` before retrying POST.

---

## 2. Actual Implementation Status
| Component | Status | Notes |
|---|---|---|
| Phase 1 Discovery & Git History | **Verified (Implemented)** | Mocked GitHub API in unit tests; real logic verified in source. |
| Phase 2 OpenAPI & Dep Graph | **Verified (Implemented + Live `oasdiff`)** | `oasdiff.exe` runs live in tests; `service_registry.source` persisted in SQLite. |
| Phase 3 OTel/Prom Ingestion (`/v1/telemetry`) | **Verified (Implemented)** | Tested via FastAPI `TestClient`; deduplication, 4xx/5xx split, counter reset verified. |
| Phase 3 Docker `--internal` OTel Sandbox | **Implemented (Mocked Subprocess)** | Code & cleanup verified; **not live-executed** (Docker daemon offline on host). |
| `run_canary_gate.py` Prometheus/Trace Queries | **Implemented (Mocked HTTP)** | Code verified; **not live-executed** against a live Prometheus/Jaeger cluster. |
| ML Inference & Explainability | **Verified (Live Artifacts)** | Verified directly against `models/minmax_scaler.pkl` & `models/xgboost_c_score_model.pkl`. |
| GitHub Webhook, Checks & Token Cache | **Verified (Mocked HTTP)** | Token cache & signature fail-closed verified; live GitHub delivery not executed. |

---

## 3. Feature Dictionary & Data Contracts

### 3.1 Exact `MODEL_FEATURES` Order (Verified Against `scaler.feature_names_in_` & `model.feature_names_in_`)
`['commit_freq', 'co_deploy_rate', 'coupling_index', 'api_changes', 'downstream_count', 'blast_radius', 'max_call_depth', 'sync_call_count', 'error_rate_pct', 'pod_restarts']`

| Feature | Formula / Definition | Source File & Function | Data Source | Range / Units | Missing Behavior | Role | Derived? |
|---|---|---|---|---|---|---|---|
| `commit_freq` | Count of 30d commits touching service | `phase1.py:get_phase1_features` | GitHub Commits API | `[0, ∞)` commits | `0` (with `history_status`) | ML Input (idx 0) | No |
| `co_deploy_rate` | `co_deploy_commits / commit_freq` | `phase1.py:get_phase1_features` | GitHub Commits API | `[0.0, 1.0]` ratio | `0.0` | ML Input (idx 1) | No |
| `coupling_index` (ML) | `commit_freq * co_deploy_rate` | `scorer.py:predict_cscore` | Phase 1 outputs | `[0, ∞)` (scaler max `25.306`) | `0.0` | ML Input (idx 2) | **Yes** |
| `advisory_coupling_index` | `0.5*min(commit_freq/24,1) + 0.5*co_deploy_rate` | `phase1.py` / `scorer.py` | Phase 1 outputs | `[0.0, 1.0]` index | `0.0` | Governance Advisory (`>0.5`) | **Yes** |
| `api_changes` | Count of `oasdiff` breaking items (`level>=3`) | `phase2.py:count_breaking_changes_detailed` | OpenAPI spec diff | `[0, ∞)` count | `0` (`spec_status` flagged) | ML Input (idx 3) | No |
| `downstream_count` | Unique direct Compose consumers | `phase2.py:analyze_downstream_impact` | Compose / `service_registry` | `[0, ∞)` services | `0` | ML Input (idx 4) | No |
| `blast_radius` | `api_changes * downstream_count` | `phase2.py` / `scorer.py` | Phase 2 outputs | `[0, ∞)` impact | `0` | ML Input (idx 5) + Hard Guardrail | **Yes** |
| `max_call_depth` | Max parent-child span depth per trace | `phase3.py:aggregate_otel_traces` | OTLP / flat spans | `[1, ∞)` hops | `None` → `INCOMPLETE` (`0` in vec) | ML Input (idx 6) + SLO | No |
| `sync_call_count` | Max outbound client spans per trace | `phase3.py:aggregate_otel_traces` | OTLP / flat spans | `[0, ∞)` calls | `None` → `INCOMPLETE` (`0` in vec) | ML Input (idx 7) + SLO | No |
| `cpu_spike_pct` | Container/pod CPU usage % | `phase3.py:aggregate_prometheus_metrics` | Prometheus / `docker stats` | `[0.0, 100+]` % | `None` → `INCOMPLETE` (`0.0` in vec) | **Governance-Only** (`>=90%`) | No |
| `mem_spike_pct` | Container/pod memory usage % | `phase3.py:aggregate_prometheus_metrics` | Prometheus / `docker stats` | `[0.0, 100+]` % | `None` → `INCOMPLETE` (`0.0` in vec) | **Governance-Only** (`>=90%`) | No |
| `error_rate_pct` | 5xx / server error % (4xx excluded) | `phase3.py:map_telemetry_to_phase3_features` | Prometheus or OTel traces | `[0.0, 100.0]` % | `None` → `INCOMPLETE` (`0.0` in vec) | ML Input (idx 8) + SLO | No |
| `pod_restarts` | K8s pod restart delta | `phase3.py:aggregate_prometheus_metrics` | K8s / Prometheus | `[0, ∞)` restarts | `None` → `INCOMPLETE` (`0` in vec) | ML Input (idx 9) + SLO | No |
| `docker_container_restart_count` | Docker `RestartCount` (non-K8s) | `phase3.py:_run_docker_ephemeral_sandbox` | `docker inspect` | `[0, ∞)` restarts | `None` | Metadata / Report only | No |

### 3.2 Correlation & Semantic Findings
- **`coupling_index` vs. `advisory_coupling_index` (Medium → Mitigated)**: `MODEL_FEATURES` uses `commit_freq * co_deploy_rate`, whereas Phase 1/UI used `0.5*min(freq/24,1) + 0.5*rate`. Both are now explicitly named and returned separately (`ml_coupling_index` vs `advisory_coupling_index`) without breaking the scaler contract.
- **`cpu_spike_pct` & `mem_spike_pct` (Low / Documented)**: Excluded from `MODEL_FEATURES` in the existing 10-feature artifact; they actively govern Phase 3 SLO checks.

---

## 4. Phase Integration & Failure Policies
- **Phase 2 Error / Incomplete Spec (Defect Fixed in Audit)**: Previously, `analyze_service()` could emit `LOW_RISK` even when Phase 2 raised an exception (`spec_status="comparison_error"`) or `spec_deleted=True`. Added a fail-closed guard in `app/services/pipeline.py` promoting `LOW_RISK` to `INCOMPLETE` (`cscore=None`) whenever `spec_deleted` is `True` or `spec_status in ("invalid", "fetch_error", "comparison_error")`.
- **Phase 3 Non-Bypass**: Verified that Phase 3 runs regardless of `blast_radius > 0` or Phase 2 errors.
- **Phase 3 Unavailable / Health-Only / Execution Failed**: Fails closed to `INCOMPLETE` (`neutral` GitHub check) on incomplete telemetry, and `HIGH_RISK` (`100.0`) on Docker `execution_failed`.

---

## 5. ML & Governance Analysis
- **Artifact & Margin Verification (Live Verified)**:
  - `MODEL_FEATURES == list(_scaler.feature_names_in_) == list(_model.feature_names_in_)` (`True`).
  - Raw XGBoost margin (`output_margin=True`) matches `sum(feature_contributions.values()) + ml_margin_bias` to `9.72e-06` (verified in `log_odds_margin` space).
  - `THRESHOLD = 28.9` is applied to `cscore = round(probability * 100, 2)` (0–100% scale).
- **Override Order in `predict_cscore()`**:
  1. Compute `ml_probability`, `ml_cscore`, `ml_decision`, and `feature_contributions`.
  2. Advisory check: `advisory_coupling_index > 0.5` → `coupling_warning = True` (no score override).
  3. Phase 2 Hard Guardrail: if `blast_radius > 0`, `probability = max(probability, 0.98)` (`phase2_blast_radius_guardrail`).
  4. Phase 3 SLO Synthesis: if any SLO threshold is breached (`pod_restarts >= 2`, `error_rate_pct > 5.0`, `max_call_depth > 3`, `sync_call_count > 4`, `cpu_spike_pct >= 90.0`, `mem_spike_pct >= 90.0`), `probability = max(probability, min(0.96, dynamic_risk))` (`phase3_slo_breach_synthesis`).
- **Fair Architecture Evaluation Protocol**: Because `predict_cscore()` returns both `ml_cscore`/`ml_decision` and final `cscore`/`decision` alongside raw features, all three candidate architectures (**1. ML-only**, **2. Existing Hybrid Governance**, **3. Tri-phase evidence-based governance**) can be evaluated on identical feature vectors and independent ground-truth incident labels using PR-AUC, ROC-AUC, F1, FNR, FPR, and calibration error.

---

## 6. Runtime Telemetry Limitations
- **Docker Daemon Offline on Audit Host**: `docker info` failed (`//./pipe/docker_engine` not found); therefore, `--internal` Docker bridge + OTel Collector sidecar + `curl` smoke-probing was **not live-executed**.
- **K8s `pod_restarts` in Docker Sidecar**: A Docker-only container sandbox does not have Kubernetes `pod_restarts` (only `docker_container_restart_count`), so `pod_restarts` remains missing unless telemetry is supplied by K8s/Prometheus (`/v1/telemetry` or `run_canary_gate.py`).
- **Observation Window**: `docker stats --no-stream` captures an instantaneous sample rather than a sustained load window.

---

## 7. Security Findings
- **Webhook HMAC (`webhook.py`)**: **No issue** — fails closed when `GITHUB_WEBHOOK_SECRET` is empty or signature is invalid.
- **Telemetry Auth (`telemetry.py`)**: **Low** — enforces `X-Cscore-Api-Key` when a repository has an `api_key`, while unkeyed repos or omitted repo still allow ingestion into `local/canary-sandbox` for backward compatibility.
- **CORS (`main.py`)**: **No issue** — uses configurable `CORS_ORIGINS` (`CSCORE_CORS_ORIGINS`) and disables `allow_credentials` if `*` is configured.
- **Local Secrets (`.env`, `*.pem`)**: **Medium** — private keys exist on disk in the backend folder (gitignored; must be moved to a secrets manager in production).
- **In-Process `BackgroundTasks` (`webhook.py`)**: **Medium** — non-durable if the FastAPI process restarts mid-PR.

---

## 8. Test Results
Command: `.venv\Scripts\python.exe -m pytest -v` → **`44 passed, 0 warnings in 4.94s`**:
- **Unit & Mocked Integration**: 42 tests across `test_db.py`, `test_phase1.py`, `test_phase2.py`, `test_phase3.py`, `test_scorer.py`, `test_triphase_integration.py`, `test_webhook.py`.
- **Real Local Binary / Artifact Integration**: `oasdiff.exe` OpenAPI diffing (`test_phase2.py`), `XGBClassifier` + `MinMaxScaler` inference (`test_scorer.py`, `test_triphase_integration.py`), and SQLite WAL concurrency (`test_triphase_integration.py`).
- **Live Infrastructure (Docker / KinD / Prometheus / GitHub)**: **0 executed** (Docker daemon offline, `kind` not installed).

---

## 9. Remaining Technical Defects (Classified)
- **Critical**: None in code; live Docker/OTel sidecar execution could not be verified on this host (Docker daemon offline).
- **High**: None remaining (Phase 2 incomplete-spec fail-closed defect fixed during this audit).
- **Medium**:
  1. `pod_restarts` is unavailable in non-K8s Docker sidecar mode (causes `INCOMPLETE` unless K8s/Prometheus supplies it).
  2. In-process `BackgroundTasks` lacks job durability across restarts.
  3. Local `.pem` files in working directory.
- **Low**:
  1. `cpu_spike_pct` and `mem_spike_pct` are governance-only in the current 10-feature model.
  2. `dashboards.py` formats `cscore=None` as `0.0` in summary views.

---

## 10. Dataset Readiness Assessment & Final Decision

**Final Status:** **READY WITH DOCUMENTED LIMITATIONS**

**Evidence Supporting Decision:**
1. All **44 automated tests pass with 0 warnings** (`pytest -q`), including the newly fixed fail-closed Phase 2 incomplete-spec guard (`test_phase2_error_does_not_bypass_phase3`).
2. `MODEL_FEATURES` order and `log_odds_margin` SHAP contribution reconstruction (`diff = 9.72e-06`) are directly verified against `models/minmax_scaler.pkl` and `models/xgboost_c_score_model.pkl`.
3. Phase 3 always executes regardless of Phase 2 outcomes, and `ml_cscore` vs. `governance_overrides` are cleanly separated for fair ablation experiments.
4. **Documented Limitation**: Live Docker + OTel sidecar and live KinD/Prometheus collection remain unverified until executed on a host with an active Docker daemon / KinD cluster.
