# C-Score Engine — Architecture & Technical Contracts

**Research Title:** *Tri-Phase CI/CD Architectural and Runtime Risk Gatekeeper*

## 1. System Overview
The C-Score Engine is a FastAPI-based CI/CD deployment risk gatekeeper that evaluates Pull Requests across three complementary phases before combining the resulting evidence through an XGBoost classifier and deterministic hybrid risk governance.

```mermaid
flowchart LR
    GH["GitHub PR / App Events"] -->|"POST /webhook/github (HMAC-SHA256)"| WH["app/github/webhook.py"]
    WH -->|"BackgroundTasks"| PL["app/services/pipeline.py: run_pipeline()"]
    PL -->|"1x per PR"| P1H["Phase 1: discovery.py + phase1.py"]
    PL -->|"per service"| P2["Phase 2: phase2.py + oasdiff"]
    PL -->|"always executed"| P3["Phase 3: phase3.py (Docker / Internal OTel Sandbox)"]
    P1H & P2 & P3 --> ML["app/ml/scorer.py (MinMaxScaler + XGBoost + Hybrid Governance)"]
    ML --> DB[("SQLite WAL: cscore.db")]
    ML --> GHC["app/github/checks.py (Check Run + PR Comment)"]
    PL --> LOGS["app/services/live_logs.py (RLock)"]
    TEL["POST /v1/telemetry (X-Cscore-Api-Key)"] --> P3M["phase3.py: map_telemetry_to_phase3_features()"] --> ML
```

## 2. Phase Responsibilities & Contracts

### Phase 1 — Historical Architectural Coupling (`app/phases/discovery.py`, `app/phases/phase1.py`)
- **Service Discovery (`discover_services`)**: Inspects repository root, Compose files (`docker-compose*.yml`), and top-level directories. Distinguishes confirmed deployable services from `uncertain` and `excluded` folders.
- **Git History (`collect_repo_history`, `get_phase1_features`)**: Collects 30-day UTC commit history once per PR (`max_pages=10`, `per_page=100`), deduplicates SHAs, filters lockfiles/generated artifacts, and computes:
  - `commit_freq`: Count of commits touching the target service in the window.
  - `co_deploy_rate`: Fraction of target-service commits that also modify at least one other confirmed service.
  - `advisory_coupling_index` (`coupling_index` in Phase 1/UI): `0.5 * min(commit_freq / 24, 1.0) + 0.5 * co_deploy_rate` in `[0.0, 1.0]`.
  - `ml_coupling_index`: `commit_freq * co_deploy_rate` (raw co-deployment interaction matching the trained ML scaler).
  - `pairwise_co_change`: Pairwise Jaccard similarity $J(A,B) = |C_A \cap C_B| / |C_A \cup C_B|$.

### Phase 2 — API & Dependency Risk (`app/phases/phase2.py`)
- **API Contract Analysis**: Locates OpenAPI/Swagger specs under `{service}/` and runs `oasdiff breaking --format json` (`level >= 3` / `ERR` = breaking).
- **HEAD SHA Isolation**: Evaluates Compose `depends_on` and HTTP/HTTPS environment URLs at `head_sha` with `persist=False` so unmerged PR edges do not contaminate `service_registry`.
- **Cycle-Safe Blast Radius**: Computes direct and transitive consumers via BFS without double counting. `downstream_count = len(direct_consumers)` and `blast_radius = api_changes * downstream_count`.
- **Persistent Provenance**: `service_registry.source` distinguishes `auto_compose` edges from `manual` edges across restarts.

### Phase 3 — Runtime Telemetry & Sandbox (`app/phases/phase3.py`, `app/api/telemetry.py`, `phase3_sandbox/run_canary_gate.py`)
- **Telemetry Ingestion (`POST /v1/telemetry`)**: Normalizes flat spans or OTLP `resourceSpans`, deduplicates `(traceId, spanId)`, detects missing parents/cycles, separates 4xx from 5xx errors, and handles Prometheus counter resets.
- **Ephemeral PR Sandbox (`_run_docker_ephemeral_sandbox`)**:
  - *Health-Only Mode (`--network none`, default)*: Verifies build, startup, OOMKill, and container exit; reports `evidence_source="container_health_only"` and `docker_container_restart_count` separately from Kubernetes `pod_restarts`.
  - *Internal Telemetry Sidecar Mode (`CSCORE_SANDBOX_TELEMETRY=true` or `enable_telemetry_sidecar=True`)*: Creates an isolated `--internal` Docker bridge network, attaches an ephemeral OTel Collector sidecar (`file` exporter), smoke-probes discovered routes internally, collects `docker stats` CPU/memory + OTLP `resourceSpans`, and tears down all resources in `finally`.
- **Canary Runner (`run_canary_gate.py`)**: Supports `--scenario live` (queries Prometheus `/api/v1/query` + Jaeger/Tempo trace backend + optional `--live-probe-url`) as well as labeled controlled simulation scenarios (`evidence_mode="controlled_simulation"`).

## 3. Feature Definitions & ML Model Contract

| # | Feature | Source Phase | In `FEATURE_NAMES` | In `MODEL_FEATURES` | Definition / Notes |
|---|---|---|---|---|---|
| 1 | `commit_freq` | Phase 1 | Yes | Yes (idx 0) | 30-day commit count for target service |
| 2 | `co_deploy_rate` | Phase 1 | Yes | Yes (idx 1) | Fraction of service commits touching >1 service |
| 3 | `coupling_index` (ML) | Phase 1→ML | Computed | Yes (idx 2) | `commit_freq * co_deploy_rate` (scaler max `25.306`) |
| 4 | `api_changes` | Phase 2 | Yes | Yes (idx 3) | `oasdiff` breaking change count |
| 5 | `downstream_count` | Phase 2 | Yes | Yes (idx 4) | Unique direct consumer count |
| 6 | `blast_radius` | Phase 2→ML | Computed | Yes (idx 5) | `api_changes * downstream_count` |
| 7 | `max_call_depth` | Phase 3 | Yes | Yes (idx 6) | Max parent-child span depth across traces |
| 8 | `sync_call_count` | Phase 3 | Yes | Yes (idx 7) | Max outbound client spans per trace |
| 9 | `cpu_spike_pct` | Phase 3 | Yes | **No** | Governs Phase 3 SLO rule (`>= 90.0%`) |
| 10 | `mem_spike_pct` | Phase 3 | Yes | **No** | Governs Phase 3 SLO rule (`>= 90.0%`) |
| 11 | `error_rate_pct` | Phase 3 | Yes | Yes (idx 8) | 5xx / server error percentage |
| 12 | `pod_restarts` | Phase 3 | Yes | Yes (idx 9) | Kubernetes pod restarts (distinct from Docker restarts) |

## 4. Hybrid Governance, Fail-Closed Checks & Recovery Policy
1. **Non-Bypassable Phase 3**: Phase 3 always executes even if Phase 2 detects `blast_radius > 0` or raises an exception.
2. **Fail-Closed GitHub Check Enforcement**:
   - `LOW_RISK` → `conclusion="success"`
   - `HIGH_RISK` → `conclusion="failure"` (+ PR comment)
   - `INCOMPLETE` (incomplete Phase 2 contract evidence or incomplete Phase 3 evidence) → `conclusion="failure"` (blocks merge when `"C-Score"` is a required check in GitHub Branch Protection)
   - Unhandled engine exception → `conclusion="failure"` with sanitized error summary (secrets, paths, internal URLs redacted)
   - No microservice changes (`not services`) → `conclusion="neutral"`
3. **Check Run Reconciliation & Orphan Recovery**:
   - Ambiguous `create_check()` failures (`ConnectionError`, `Timeout`, `5xx`) reconcile via `find_existing_check()` (`GET .../commits/{head_sha}/check-runs`, matching exact repo, `head_sha`, `"C-Score"`, and active `queued`/`in_progress` status) before retrying POST. If reconciliation itself fails, POST is never blindly retried.
   - `live_logs` tracks `engineStatus` independently from `githubReportingStatus` (`reported`, `in_progress_orphaned`, `failed`). Orphaned `in_progress` checks emit an `[ALERT]` log with `check_id` and can be recovered by re-running the check in GitHub UI or pushing a PR `synchronize` commit.
   - Rate-limit responses (`429`, `403` with `X-RateLimit-Remaining: 0` or `Retry-After`) honor bounded waits (`<= 10s`); longer waits fail safely.
4. **Hybrid Overrides (`scorer.py`)**:
   - Raw ML score (`ml_cscore`, `ml_decision`) and log-odds SHAP contributions (`feature_contributions`, `contribution_space="log_odds_margin"`) are computed first.
   - `blast_radius > 0` forces `probability >= 0.98` (`phase2_blast_radius_guardrail`).
   - Any Phase 3 SLO breach (`pod_restarts >= 2`, `error_rate_pct > 5.0`, `max_call_depth > 3`, `sync_call_count > 4`, `cpu_spike_pct >= 90.0`, `mem_spike_pct >= 90.0`) applies `phase3_slo_breach_synthesis` (`<= 0.96`).
   - GitHub Branch Protection must be configured in repository settings with `"C-Score"` as a required status check.

## 5. Known Limitations
- FastAPI `BackgroundTasks` are in-process and not durable across server restarts.
- Training scripts/datasets for the pre-existing `models/xgboost_c_score_model.pkl` and `models/minmax_scaler.pkl` are not present in this repository.
- Live `--internal` Docker + OTel sidecar mode requires Docker daemon access and pulling `otel/opentelemetry-collector-contrib:0.98.0` and `curlimages/curl:8.7.1`.
