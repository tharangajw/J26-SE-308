# Real Repository Validation Results

## Priority 1 Finding — `coupling_index = 0.521` vs. `6.0`
- **Root Cause:** `phase1.get_phase1_features()` returns BOTH:
  - `p1["coupling_index"]` = `compute_advisory_coupling_index(16, 0.375)` = `round(0.5 * min(16/24, 1.0) + 0.5 * 0.375, 3)` = **`0.521`** (normalized `[0, 1]` Phase 1 dashboard advisory).
  - `p1["ml_coupling_index"]` = `round(16 * 0.375, 4)` = **`6.0`** (production ML feature `commit_freq * co_deploy_rate`, recomputed inside `scorer.predict_cscore()`).
- **Correction Implemented:** Updated `pipeline.py` and `runner_phase3.py` so `feature_provenance["coupling_index"]` records `p1["ml_coupling_index"]` (`6.0`) instead of `p1["coupling_index"]` (`0.521`), eliminating the provenance-value mismatch while keeping the advisory `[0, 1]` index for dashboards.

---

## Repository A — `tharangajw/spring-petclinic-microservices` (`spring-petclinic-visits-service`)
- **Discovery:** 8/8 `java_spring` services confirmed; 30 real Git commits inspected.
- **Decision:** `INCOMPLETE` (`cscore = None`, `ml_cscore = None`, `overrides = ['phase2_incomplete_spec_evidence']`, GitHub Check = `failure`).

| Feature | Raw / Extracted Value | Formula / Method | Source / Provenance | Semantic Compatibility | Eligible for Prod ML? |
|---|---|---|---|---|---|
| `commit_freq` | `16` | 30d rolling commit count | `git_history` (`complete`) | `VERIFIED_COMPATIBLE` | Yes |
| `co_deploy_rate` | `0.375` | `co_change_commits / commit_freq` | `git_co_change_proxy` (`is_static_proxy=True`) | `CONDITIONALLY_COMPATIBLE` | Yes (proxy) |
| `coupling_index` | `6.0` (advisory `0.521`) | `commit_freq * co_deploy_rate` | `git_co_change_proxy` (`is_static_proxy=True`) | `CONDITIONALLY_COMPATIBLE` | Yes (proxy) |
| `api_changes` | `0` | Static Spring route diff (no OpenAPI) | `source_inferred` (`partial`, `is_static_proxy=True`) | `INCOMPATIBLE` (for ML) | **No** (blocked by guardrail) |
| `downstream_count` | `0` | Compose `depends_on` graph | `docker_compose` (`complete`) | `CONDITIONALLY_COMPATIBLE` | Yes |
| `blast_radius` | `0` | `api_changes * downstream_count` | `source_inferred` (`partial`) | `INCOMPATIBLE` (for ML) | **No** |
| `max_call_depth` | `None` | No OTel spans | `unavailable` | `UNAVAILABLE` | **No** |
| `sync_call_count` | `None` | No OTel spans | `unavailable` | `UNAVAILABLE` | **No** |
| `error_rate_pct` | `None` | No HTTP probes / server spans | `unavailable` | `UNAVAILABLE` | **No** |
| `pod_restarts` | `None` | No K8s/Docker restart count | `unavailable` | `UNAVAILABLE` | **No** |

---

## Repository B — `local/sample-microservices` (`book-service`)
- **Discovery:** `['book-service', 'gateway', 'order-service', 'user-service']` (`node_js`); no `.git` history.
- **Decision:** `INCOMPLETE` (`cscore = None`, `ml_cscore = None`, `overrides = ['phase2_incomplete_spec_evidence']`, GitHub Check = `failure`).

| Feature | Raw / Extracted Value | Formula / Method | Source / Provenance | Semantic Compatibility | Eligible for Prod ML? |
|---|---|---|---|---|---|
| `commit_freq` | `0` | 30d rolling commit count | `git_history` (`empty` / `unavailable`) | `UNAVAILABLE` | **No** |
| `co_deploy_rate` | `0.0` | `0` commits | `git_co_change_proxy` (`unavailable`) | `UNAVAILABLE` | **No** |
| `coupling_index` | `0.0` | `commit_freq * co_deploy_rate` | `git_co_change_proxy` (`unavailable`) | `UNAVAILABLE` | **No** |
| `api_changes` | `0` | Static Express route diff (no OpenAPI) | `source_inferred` (`partial`, `is_static_proxy=True`) | `INCOMPATIBLE` (for ML) | **No** |
| `downstream_count` | `2` (`gateway`, `order-service`) | Compose `depends_on` graph | `docker_compose` (`complete`) | `CONDITIONALLY_COMPATIBLE` | Yes |
| `blast_radius` | `0` | `api_changes * downstream_count` | `source_inferred` (`partial`) | `INCOMPATIBLE` (for ML) | **No** |
| `max_call_depth` | `None` | No OTel spans | `unavailable` | `UNAVAILABLE` | **No** |
| `sync_call_count` | `None` | No OTel spans | `unavailable` | `UNAVAILABLE` | **No** |
| `error_rate_pct` | `None` | No HTTP probes / server spans | `unavailable` | `UNAVAILABLE` | **No** |
| `pod_restarts` | `None` | No K8s/Docker restart count | `unavailable` | `UNAVAILABLE` | **No** |
