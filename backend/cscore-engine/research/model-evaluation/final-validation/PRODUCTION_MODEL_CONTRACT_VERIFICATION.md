# Production Model Contract Verification

- **Status:** **VERIFIED**
- **Artifact:** `backend/cscore-engine/models/logistic_regression.joblib`
- **Pipeline Structure:** `sklearn.pipeline.Pipeline([('scaler', StandardScaler()), ('model', LogisticRegression())])`
- **Threshold:** `40.5` (`THRESHOLD = 40.5`, internal probability `0.405`)
- **Ordered `MODEL_FEATURES` (10):**
  1. `commit_freq`
  2. `co_deploy_rate`
  3. `coupling_index`
  4. `api_changes`
  5. `downstream_count`
  6. `blast_radius`
  7. `max_call_depth`
  8. `sync_call_count`
  9. `error_rate_pct`
  10. `pod_restarts`
- **Contract Checks Observed:**
  - `MinMaxScaler` absent from `app/ml/scorer.py` (`False`).
  - `xgboost` absent from `app/ml/scorer.py` (`False`).
  - `_coerce_finite_float()` rejects `None`, `NaN`, `Infinity`, `bool`, and non-numeric strings with `ValueError`; legitimate `0.0` preserved (`ZERO_PRED: ml_cscore=5.08, cscore=5.08, decision=LOW_RISK`).
  - `POST /score` returns HTTP `422` when required `MODEL_FEATURES` are `None` or missing.
  - Synchronous (`pipeline.py`) and runner-native (`runner_phase3.py`) paths both invoke `evaluate_service_risk()`, aggregate `feature_provenance`, and fail closed on missing evidence or execution failures.
