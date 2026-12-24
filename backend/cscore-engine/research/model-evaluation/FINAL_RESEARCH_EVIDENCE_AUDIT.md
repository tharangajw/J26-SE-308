# Final Research Evidence Audit — Tri-Phase CI/CD Architectural and Runtime Risk Gatekeeper

**Project:** Tri-Phase CI/CD Architectural and Runtime Risk Gatekeeper (`C-Score Engine`)  
**Repository:** `E:\Research 4th year\J26-SE-308\backend\cscore-engine`  
**Audit Date:** 2026-12-24  
**Audit Mode:** Strictly read-only consolidation of verified repository artifacts and recorded experimental outputs. No existing files, models, scalers, datasets, or thresholds were modified.

---

## 1. Executive Summary
This audit consolidates all verified software, ML, and governance evidence for the **C-Score Engine**. Across the repository:
- **Software & Gatekeeper Engineering:** The tri-phase pipeline (Phase 1 Git coupling, Phase 2 `oasdiff` + Compose dependency blast radius, Phase 3 OTel/Prometheus runtime telemetry & Docker sandbox) is implemented and verified with **47 passing backend tests** (`0` warnings) plus **3 passing policy-logic unit tests**. Fail-closed GitHub Check enforcement (`INCOMPLETE` and unhandled exceptions → `conclusion="failure"`) and Check Run reconciliation are implemented and verified with mocked GitHub APIs.
- **ML & Governance Evaluation:** On synthetic datasets **V2** (`N=10,000`, `2,000` held-out test) and **V3** (`N=9,000` distribution-shift stress test), **Logistic Regression (`0.405`)** achieves the highest ML-only ROC-AUC, MCC, and lowest Brier score (`ROC-AUC = 0.7022` V2 / `0.7606` V3; `MCC = 0.2858` V2 / `0.3818` V3; `Brier = 0.2053` V2 / `0.2003` V3; calibration-specific reliability diagrams are unavailable), while **Research XGBoost (`0.360`)** achieves higher recall (`0.6298` V2 / `0.8029` V3) at higher FPR (`0.3580` V2 / `0.4564` V3).
- **Critical Governance Finding:** Offline policy ablation (`run_policy_ablation.py`) shows that the current production rule (`P0`, unconditional `blast_radius > 0 → 0.98` + broad SLO synthesis) drives V2/V3 FPR to **`87.0%–93.0%`** and lowers MCC (`0.1257–0.1567`). As an **elevated-risk review candidate**, **`P1`/`P3_STRICT`** (routing static `blast_radius > 0` and structural indicators `max_call_depth > 3`, `sync_call_count > 4` to `ELEVATED_RISK`) cuts FPR by **26–30 percentage points** relative to `P0` and nearly doubles V3 MCC (`0.153 → 0.298` on LR), though it still trails `ML_ONLY` on MCC (`0.1897` vs. `0.2858` on V2 LR; `0.2984` vs. `0.3818` on V3 LR) and is not universally optimal.

---

## 2. Research Objective and Proposed Architecture
- **Objective:** Assess pre-deployment and canary-stage risk for microservice Pull Requests by combining:
  1. **Phase 1 (Pre-Build):** Historical Git co-change coupling (`discovery.py`, `phase1.py`).
  2. **Phase 2 (Build):** OpenAPI breaking-change detection (`oasdiff`) and ephemeral `head_sha` Compose dependency blast radius (`phase2.py`).
  3. **Phase 3 (Runtime):** OpenTelemetry trace depth/outbound calls and Prometheus/K8s/Docker runtime metrics (`phase3.py`, `telemetry.py`).
  4. **Scoring & Governance:** 10-feature ML probability prediction paired with deterministic fail-closed guardrails (`scorer.py`, `pipeline.py`, `checks.py`).
- **Evidence Sources:** `docs/ARCHITECTURE.md`, `docs/FINAL_TECHNICAL_AUDIT.md`, `app/services/pipeline.py`, `app/ml/scorer.py`.

---

## 3. Dataset Description and Quality Audit
Verified from `research/model-evaluation/dataset_v2.csv`, `dataset_v3.csv`, `train_test_split.joblib`, and `metadata.json`:

| Dataset | Rows × Cols | Nulls / Duplicates | Class Balance (`deployment_failure`) | Scenarios (`N` each) | Role |
|---|---|---|---|---|---|
| **V2 (`dataset_v2.csv`)** | `10,000 × 12` | `0` / `0` | `0`: `6,346` (63.5%), `1`: `3,654` (36.5%) | `healthy` (`2524`), `coupled` (`1674`), `runtime_risk` (`1588`), `mixed` (`1517`), `api_risk` (`1480`), `combined` (`1217`) | Development (`8,000` train) & locked held-out test (`2,000` test: `732` pos, `1,268` neg) |
| **V3 (`dataset_v3.csv`)** | `9,000 × 12` | `0` / `0` | `0`: `4,739` (52.7%), `1`: `4,261` (47.3%) | `baseline_healthy`, `architecture_drift`, `runtime_burst`, `healthy_high_activity`, `combined_stress`, `dependency_cascade` (`1,500` each) | Distribution-shift stress test (not used for training or threshold tuning) |

**Quality & Scope Limitations:**
- Both datasets are **synthetic** (`metadata.json`: *"Synthetic datasets are not real-world production evidence"*).
- Only the 10 `MODEL_FEATURES` are present; `cpu_spike_pct`, `mem_spike_pct`, `confirmed_consumer_count`, `oom_killed`, and `INCOMPLETE` evidence states are **absent** from V2 and V3.

---

## 4. Experimental Methodology
- **Identical Sample Control:** All three research models (`logistic_regression.joblib`, `random_forest.joblib`, `xgboost_model.json`) were evaluated on the exact same `X_test` (`N=2,000`) and `V3` (`N=9,000`) feature matrices in `MODEL_FEATURES` order.
- **Separation of ML vs. Governance:** Continuous probability metrics (`ROC-AUC`, `PR-AUC`, `Brier`) are reported **only** for ML-only predictions (`ML_ONLY`). Deterministic governance modes (`P0`, `P1`, `P2`, `P3_STRICT`, `P3_CONSERVATIVE`) are evaluated strictly with thresholded decision metrics (`Accuracy`, `Precision`, `Recall`, `F1`, `MCC`, `FPR`, `FNR`, confusion matrix, and decision flips) because hard `0.98` overrides collapse continuous probability rankings into tied point-masses.
- **Methodological Note (Rounding):** Production `scorer.py` rounds `round(prob * 100, 2) > THRESHOLD`, whereas offline scripts check `prob > thr` directly (difference affects only probabilities within `±0.00005` of the boundary).

---

## 5. Baseline Model Evaluation (V2 Held-Out Test, `N = 2,000`)
Verified from `research/model-evaluation/baseline_results.csv` and `verify_models.py` at default threshold `>= 0.50`:

| Model | Thr | Acc | Prec | Rec | F1 | ROC-AUC | PR-AUC | MCC | Brier | FPR | FNR | TP / FP / FN / TN |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Logistic Regression** | `0.50` | `0.6830` | `0.6150` | `0.3579` | `0.4525` | `0.7022` | `0.5619` | `0.2689` | `0.2053` | `0.1293` | `0.6421` | 262 / 164 / 470 / 1104 |
| **Random Forest** | `0.50` | `0.6735` | `0.5788` | `0.3962` | `0.4704` | `0.6820` | `0.5494` | `0.2554` | `0.2102` | `0.1664` | `0.6038` | 290 / 211 / 442 / 1057 |
| **Research XGBoost** | `0.50` | `0.6745` | `0.5832` | `0.3880` | `0.4660` | `0.6853` | `0.5387` | `0.2558` | `0.2104` | `0.1601` | `0.6120` | 284 / 203 / 448 / 1065 |

At `0.50`, all three models suffer severe False Negative Rates (`60.4%–64.2%`).

---

## 6. Threshold Selection
Locked thresholds recorded in `metadata.json` were selected using **out-of-fold (OOF) maximum-MCC analysis** (distinct from any separate FPR-constrained threshold analysis):
- **Logistic Regression:** `0.405`
- **Random Forest:** `0.425`
- **Research XGBoost:** `0.360`

Applying these locked OOF maximum-MCC thresholds on V2 `X_test` (`run_policy_ablation.py`, `ML_ONLY`) improves Recall and F1/MCC over the default `0.50` cutoff:
- **LR (`0.405`):** Recall `0.3579 → 0.5724`, F1 `0.4525 → 0.5550`, MCC `0.2689 → 0.2858`, FPR `0.1293 → 0.2831`.
- **RF (`0.425`):** Recall `0.3962 → 0.5396`, F1 `0.4704 → 0.5360`, MCC `0.2554 → 0.2652`, FPR `0.1664 → 0.2737`.
- **XGB (`0.360`):** Recall `0.3880 → 0.6298`, F1 `0.4660 → 0.5598`, MCC `0.2558 → 0.2627`, FPR `0.1601 → 0.3580`.

*Artifact Gap:* The underlying OOF maximum-MCC sweep tables/curves and any separate FPR-constrained threshold sweep artifacts are **not stored** in `research/model-evaluation/`.

---

## 7. Calibration Evaluation
Verified Brier Scores for `ML_ONLY` predictions (`run_policy_ablation.py`):
- **V2 (`N=2,000`):** LR `0.2053` < RF `0.2102` < Research XGB `0.2104`
- **V3 (`N=9,000`):** LR `0.2003` < Research XGB `0.2048` < RF `0.2110`

Based on Brier scores alongside ROC-AUC and MCC, Logistic Regression achieves the lowest Brier score (`0.2053` V2, `0.2003` V3) among the three research models. However, **reliability diagrams, Expected Calibration Error (ECE), and calibration-specific experiments (e.g., Platt scaling or Isotonic regression) are unavailable** in `research/model-evaluation/`, so formal calibration superiority is not claimed.

---

## 8. Feature Ablation
- **Individual ML Feature Ablation:** **Not present** in `research/model-evaluation/` (no feature-drop retraining CSVs exist; only the 10-feature models are stored).
- **Architectural Phase Ablation:** Verified in `run_ablation_study.py` and `run_policy_ablation.py` (Section 11 below).

---

## 9. Scenario-Based Generalization
- **Leave-One-Scenario-Out (LOSO) CV:** **Not present** in `research/model-evaluation/` (no LOSO-retrained models or CSVs exist).
- **Per-Scenario Evaluation on V2 `X_test` (`ML_ONLY`, locked thresholds):**
  - `healthy` (`N=505`, `82` pos, `423` neg): LR Recall `0.0244` (`80` FN), RF `0.0488` (`78` FN), XGB `0.0854` (`75` FN); FPR `0.0142–0.0520`.
  - `combined` (`N=244`, `150` pos, `94` neg): Recall `0.8933` (LR), `0.8000` (RF), `0.9067` (XGB); FPR **`0.7766`** (LR), **`0.7660`** (RF), **`0.8298`** (XGB).
  - `api_risk`, `coupled`, `mixed`, `runtime_risk`: Recall `0.4576–0.6587`, FPR `0.3081–0.5114`.

---

## 10. Distribution-Shift Evaluation (V2 → V3, `N = 9,000`)
Verified `ML_ONLY` metrics on `dataset_v3.csv` (`run_policy_ablation.py`):
- **Logistic Regression (`0.405`):** `Acc=0.6850`, `Prec=0.6389`, `Rec=0.7695`, `F1=0.6982`, `ROC-AUC=0.7606`, `PR-AUC=0.7183`, `MCC=0.3818`, `Brier=0.2003`, `FPR=0.3910`, `FNR=0.2305`.
- **Random Forest (`0.425`):** `Acc=0.6663`, `Prec=0.6293`, `Rec=0.7184`, `F1=0.6709`, `ROC-AUC=0.7320`, `PR-AUC=0.6840`, `MCC=0.3385`, `Brier=0.2110`, `FPR=0.3805`, `FNR=0.2816`.
- **Research XGBoost (`0.360`):** `Acc=0.6663`, `Prec=0.6126`, `Rec=0.8029`, `F1=0.6950`, `ROC-AUC=0.7471`, `PR-AUC=0.7002`, `MCC=0.3564`, `Brier=0.2048`, `FPR=0.4564`, `FNR=0.1971`.
- **Shift Observation:** V3 is a **synthetic stress-shift evaluation** (not real-world distribution-shift validation) with a higher synthetic positive-class prevalence (`47.3%` vs. `36.5%` in V2) and a deliberately altered synthetic scenario composition. Because class prevalence directly influences PR-AUC, higher PR-AUC on V3 (`0.684–0.718` vs. `0.539–0.562` on V2) cannot independently demonstrate improved generalization. Moreover, FPR increases across all three research models from V2 to V3 (`LR: 0.2831 → 0.3910`, `RF: 0.2737 → 0.3805`, `XGB: 0.3580 → 0.4564`), while `baseline_healthy` FNR remains `89.0%–94.5%`.

---

## 11. Hybrid Governance Ablation (`run_policy_ablation.py`)
Verified across `policy_ablation_results.csv` and `policy_ablation_scenarios.csv`:

| Dataset | Model | Policy | Acc | Rec | Prec | F1 | MCC | FPR | FNR | Flips (TP / FP) | States (`L / E / H`) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **V2** | **LR** | `ML_ONLY` | 0.6640 | 0.5724 | 0.5386 | 0.5550 | **0.2858** | **0.2831** | 0.4276 | 0 (0/0) | 1222 / 0 / 778 |
| **V2** | **LR** | `P0` | 0.4290 | 0.9536 | 0.3865 | 0.5500 | 0.1298 | 0.8738 | 0.0464 | 1028 (279/749) | 194 / 0 / 1806 |
| **V2** | **LR** | `P1` / `P3_STRICT` | 0.5370 | 0.7964 | 0.4287 | 0.5574 | 0.1897 | 0.6128 | 0.2036 | 582 (164/418) | 156 / 484 / 1360 |
| **V2** | **LR** | `P2` | 0.4945 | 0.9057 | 0.4131 | 0.5674 | 0.1970 | 0.7429 | 0.0943 | 827 (244/583) | 156 / 239 / 1605 |
| **V2** | **LR** | `P3_CONSERVATIVE` | 0.4200 | 0.9672 | 0.3839 | 0.5497 | 0.1281 | 0.8959 | 0.0328 | 1066 (289/777) | 156 / 484 / 1360 |
| **V3** | **LR** | `ML_ONLY` | 0.6850 | 0.7695 | 0.6389 | 0.6982 | **0.3818** | **0.3910** | 0.2305 | 0 (0/0) | 3868 / 0 / 5132 |
| **V3** | **LR** | `P0` | 0.5079 | 0.9878 | 0.4902 | 0.6553 | 0.1530 | 0.9236 | 0.0122 | 3454 (930/2524) | 414 / 0 / 8586 |
| **V3** | **LR** | `P1` / `P3_STRICT` | 0.6162 | 0.8845 | 0.5599 | 0.6858 | 0.2984 | 0.6250 | 0.1155 | 1599 (490/1109) | 353 / 1916 / 6731 |
| **V3** | **LR** | `P2` | 0.5686 | 0.9378 | 0.5248 | 0.6730 | 0.2412 | 0.7635 | 0.0622 | 2482 (717/1765) | 353 / 1033 / 7614 |
| **V3** | **LR** | `P3_CONSERVATIVE` | 0.5027 | 0.9894 | 0.4876 | 0.6532 | 0.1400 | 0.9350 | 0.0106 | 3515 (937/2578) | 353 / 1916 / 6731 |

*(RF and Research XGBoost follow the identical pattern in `policy_ablation_results.csv`.)*

---

## 12. Fail-Closed Policy Validation
- **Production Pipeline Tests (`tests/test_phase3.py`, `tests/test_triphase_integration.py`):** `47 passed, 0 warnings` verifying that `INCOMPLETE` (Phase 2 invalid/deleted/fetch-error specs or Phase 3 missing/health-only/static telemetry) and unhandled exceptions complete GitHub Check Runs with `conclusion="failure"` (using mocked GitHub APIs).
- **Offline Policy Logic Tests (`research/model-evaluation/test_policy_logic.py`):** `3 passed` on synthetic unit-test fixtures verifying fail-closed `INCOMPLETE`, `execution_failed`, `oom_killed`, and `confirmed_consumer_count > 0` vs. `ELEVATED_RISK` for static `blast_radius > 0`.

---

## 13. Production Integration Compatibility
Verified in our Read-Only Research Model Integration Compatibility Audit:
- All 3 research models match `MODEL_FEATURES` (`10/10` exact names & order).
- **Incompatibilities preventing direct drop-in:**
  1. Production `scorer.py` unconditionally applies `models/minmax_scaler.pkl`, which would double-scale `logistic_regression.joblib` (`Pipeline(StandardScaler)`) and corrupt unscaled `random_forest.joblib` and `xgboost_model.json`.
  2. `scorer.py` uses `joblib.load()` (cannot load `xgboost_model.json`).
  3. `THRESHOLD = 28.9` is global in `config.py` and hardcoded in `run_canary_gate.py`.
  4. `_compute_contributions()` uses XGBoost's `get_booster()`, which does not support LR or RF.
- **Production XGBoost (`models/xgboost_c_score_model.pkl`):** Training provenance is missing from the repository, so it cannot be fairly compared against the V2/V3 research models.

---

## 14. Key Findings
1. **Unconditional static `blast_radius > 0 → 0.98` (`P0`) causes excessive false positives (`87%–93%` FPR)** on V2/V3 because Compose `depends_on` edges are static configuration, not confirmed endpoint-level breaking calls (`confirmed_consumer_count` is currently `0` in `phase2.py`).
2. **Elevated-risk review candidate (`P1`/`P3_STRICT`) vs. `P0` and `ML_ONLY`:** Routing static `blast_radius > 0` and structural indicators (`max_call_depth > 3`, `sync_call_count > 4`) to `ELEVATED_RISK` cuts FPR by `26–30` percentage points and nearly doubles V3 MCC relative to `P0`, while preserving `80%–90%` recall. However, `P1`/`P3_STRICT` still yields lower MCC and higher FPR than `ML_ONLY` on V2 and V3 and is presented strictly as an elevated-risk review candidate, not as universally optimal.
3. **Moderate standalone discrimination/ranking performance (`ROC-AUC = 0.6820–0.7022` on V2) and low healthy-scenario recall:** In `healthy` (V2) and `baseline_healthy` (V3) scenarios, all three 10-feature models exhibit low failure recall (`2.44%–8.54%` on V2 `healthy`; `5.50%–11.00%` on V3 `baseline_healthy`), showing that failing samples whose observed 10-feature values fall within healthy ranges are not reliably separated by the models at their locked thresholds.

---

## 15. Limitations and Threats to Validity
1. **Synthetic Data Validity:** V2 and V3 are synthetic; real-world `blast_radius > 0` prevalence and failure correlation may differ substantially.
2. **Missing Telemetry Columns:** `cpu_spike_pct`, `mem_spike_pct`, `confirmed_consumer_count`, `oom_killed`, and `INCOMPLETE` states are absent from V2/V3.
3. **Missing Research Artifacts:** OOF threshold-sweep curves, feature-ablation CSVs, LOSO CV results, and production XGBoost training provenance are not in the repository.
4. **Infrastructure Verification:** Live Docker `--internal` OTel sidecar, live KinD/Prometheus scraping, and live GitHub Branch Protection enforcement were not executed on this host (Docker daemon offline, `kind` not installed).

---

## 16. Research Contributions
1. An implemented prototype of a fail-closed **Tri-Phase CI/CD Gatekeeper** integrating Git evolution (Phase 1), `oasdiff` + `head_sha` Compose blast radius (Phase 2), and OTel/Prometheus/Docker runtime analysis (Phase 3) with Check Run reconciliation and orphaned-check alerting.
2. Empirical evidence across V2 and V3 demonstrating the **precision–recall collapse** of unconditional static-dependency guardrails (`P0`) and quantifying how **tiered evidence classification (`P3_STRICT`)** mitigates false positives without hiding `ELEVATED_RISK` signals.

---

## 17. Recommended Real-World Shadow Validation
1. Deploy `cscore-engine` in **shadow mode** on 50–100 real microservice PRs using a **Model Bundle Registry** (`CSCORE_MODEL_ID`) logging `ml_probability`, `P0`, `P1`/`P3_STRICT`, and `P2` side-by-side without blocking merges initially.
2. Implement endpoint-level `confirmed_consumer_count` in `phase2.py` (matching `oasdiff` changed paths against OTel trace callers or source HTTP client ASTs).
3. Collect post-deployment incident/rollback labels (24–72h window) to validate real-world precision, recall, MCC, and threshold calibration.

---

## 18. Final Conclusion
The available automated unit tests (`47` backend tests + `3` policy-logic tests) and mocked integration tests passed, while live infrastructure execution (Docker/KinD/Prometheus) and end-to-end GitHub Branch Protection enforcement remain unverified on this host. **Neither the current unconditional `P0` hybrid rules nor any standalone ML model is yet validated for autonomous production replacement** without real-world shadow evaluation and endpoint-level consumer confirmation.

---

## Appendix A — Verified Artifacts
- Production source & tests: `app/`, `tests/` (`47 passed, 0 warnings`)
- Production artifacts: `models/xgboost_c_score_model.pkl`, `models/minmax_scaler.pkl`
- Research datasets & splits: `research/model-evaluation/dataset_v2.csv`, `dataset_v3.csv`, `train_test_split.joblib`, `metadata.json`
- Research models: `research/model-evaluation/logistic_regression.joblib`, `random_forest.joblib`, `xgboost_model.json`
- Verification & ablation outputs: `research/model-evaluation/baseline_results.csv`, `verify_models.py`, `run_ablation_study.py`, `run_policy_ablation.py`, `policy_ablation_results.csv`, `policy_ablation_scenarios.csv`, `test_policy_logic.py` (`3 passed`)

## Appendix B — Unresolved Research Limitations
- No OOF threshold-sweep curves, feature-ablation CSVs, or LOSO CV results in `research/model-evaluation/`.
- Production `models/xgboost_c_score_model.pkl` training provenance is unverified.
- `confirmed_consumer_count` is hardcoded to `0` in `phase2.py`.
- Live Docker/KinD/Prometheus and live GitHub Branch Protection were not executed on this host.

## Appendix C — Claims That MUST NOT Be Made in the Final Thesis
1. *"Synthetic V2/V3 evaluation proves real-world CI/CD deployment failure performance."*
2. *"The system prevents 100% of deployment failures."*
3. *"Policy P1 is universally optimal across all microservice environments."*
4. *"Live GitHub Branch Protection enforcement and live Docker/KinD OTel telemetry were verified end-to-end on this host."*
5. *"Static `blast_radius > 0` proves a downstream consumer calls the broken API endpoint."*
6. *"Production XGBoost was trained on V2 or can be fairly compared as an independent held-out baseline."*

## Appendix D — Proposed Structure for Final Research Results Chapter
1. **Experimental Setup & Datasets** (V2 split, V3 shift scenarios, locked thresholds, missing-field disclosures).
2. **ML-Only Model Comparison** (LR vs. RF vs. Research XGBoost on V2 & V3; calibration & scenario-wise FNR/FPR).
3. **Hybrid Governance Ablation** (ML-only vs. P0 vs. P1 vs. P2 vs. P3-Strict vs. P3-Conservative; decision-flip accounting).
4. **System & Fail-Closed Engineering Validation** (47 backend tests + 3 policy logic tests, Check Run reconciliation, limitations).
5. **Threats to Validity & Real-World Shadow Validation Roadmap**.
