"""Regression tests for the Stage 1-4 Production Readiness Audit fixes."""
from datetime import datetime, timezone
import math
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _valid_features() -> dict:
    return {
        "commit_freq": 0.0,
        "co_deploy_rate": 0.0,
        "api_changes": 0.0,
        "downstream_count": 0.0,
        "max_call_depth": 0.0,
        "sync_call_count": 0.0,
        "cpu_spike_pct": 0.0,
        "mem_spike_pct": 0.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 0.0,
    }


def test_fix2_scorer_rejects_none_nan_inf_and_preserves_zero():
    from app.core.config import THRESHOLD
    from app.ml.scorer import predict_cscore

    zero_res = predict_cscore(_valid_features())
    assert zero_res["decision"] in ("LOW_RISK", "HIGH_RISK")
    assert zero_res["threshold"] == THRESHOLD

    opt_res = predict_cscore({**_valid_features(), "cpu_spike_pct": None, "mem_spike_pct": None})
    assert opt_res["ml_cscore"] == zero_res["ml_cscore"]

    for req_key in (
        "commit_freq", "co_deploy_rate", "api_changes", "downstream_count",
        "max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts",
    ):
        with pytest.raises(ValueError):
            predict_cscore({**_valid_features(), req_key: None})
        with pytest.raises(ValueError):
            predict_cscore({**_valid_features(), req_key: math.nan})
        with pytest.raises(ValueError):
            predict_cscore({**_valid_features(), req_key: math.inf})
        with pytest.raises(ValueError):
            predict_cscore({**_valid_features(), req_key: True})


def test_fix2_score_api_returns_422_on_missing_or_null_required_features():
    from app.api.routes import router as api_router
    from app.core.config import THRESHOLD

    test_app = FastAPI()
    test_app.include_router(api_router)
    client = TestClient(test_app)

    resp_null = client.post("/score", json={**_valid_features(), "error_rate_pct": None})
    assert resp_null.status_code == 422

    resp_missing = client.post("/score", json={"commit_freq": 1.0})
    assert resp_missing.status_code == 422

    resp_ok = client.post("/score", json=_valid_features())
    assert resp_ok.status_code == 200
    assert resp_ok.json()["threshold"] == THRESHOLD


def test_fix4_openapi_discovery_uses_repo_scan_cache_with_rev_isolation(monkeypatch):
    from app.core.provenance import RepoScanCache
    from app.phases import phase2

    fetch_calls = []

    def _fake_fetch(inst, full_name, path, ref):
        fetch_calls.append((path, ref))
        if path == "orders/openapi.yaml":
            return f"openapi: 3.0.0\npaths: {{}}\n# {ref}\n"
        return None

    monkeypatch.setattr(phase2, "fetch_file", _fake_fetch)
    cache = RepoScanCache()

    r1 = phase2._discover_openapi_specs(1, "org/repo", "orders", "main", "sha1", scan_cache=cache)
    assert r1["status"] == "available"
    first_count = len(fetch_calls)

    r2 = phase2._discover_openapi_specs(1, "org/repo", "orders", "main", "sha1", scan_cache=cache)
    assert r2["status"] == "available"
    assert len(fetch_calls) == first_count

    r3 = phase2._discover_openapi_specs(1, "org/repo", "orders", "main", "sha2", scan_cache=cache)
    assert "# sha2" in r3["new_text"]
    assert ("orders/openapi.yaml", "sha2") in fetch_calls


def test_fix1_runner_callback_provenance_cache_and_execution_failed_parity(monkeypatch):
    from app.core.config import MODEL_FEATURES
    from app.core.provenance import RepoScanCache
    from app.github.checks import classify_check_outcome
    from app.phases import runner_phase3

    saved_runs = []
    seen_cache = []

    monkeypatch.setattr(runner_phase3.db, "get_runner_job", lambda job_id: {
        "job_id": job_id,
        "repo_id": 1,
        "installation_id": 10,
        "repo_full_name": "org/repo",
        "pr_number": 5,
        "head_sha": "a" * 40,
        "base_branch": "main",
        "base_sha": "base123",
        "service_name": "orders",
        "status": "dispatched",
        "batch_id": "b1",
        "check_id": None,
    })
    monkeypatch.setattr(runner_phase3.db, "finish_runner_job_and_claim_finalization", lambda *a, **kw: {"already_terminal": False, "claimed_finalization": True, "peers": []})
    monkeypatch.setattr(runner_phase3.db, "save_canary_run", lambda **kw: None)
    monkeypatch.setattr(runner_phase3.db, "save_run", lambda repo_id, pr, sha, svc, res: saved_runs.append(res))
    monkeypatch.setattr(runner_phase3, "_finalize_batch_github_check", lambda *a, **kw: None)

    monkeypatch.setattr(runner_phase3, "get_phase1_features", lambda *a, **kw: {
        "commit_freq": 2.0,
        "co_deploy_rate": 0.1,
        "coupling_index": 0.2,
        "evidence": {"history_status": "complete", "history_complete": True},
    })

    def _fake_p2(*a, scan_cache=None, **kw):
        seen_cache.append(scan_cache)
        return {
            "api_changes": 0,
            "downstream_count": 0,
            "blast_radius": 0,
            "breaking_messages": [],
            "downstream_services": [],
            "spec_status": "no_breaking_changes",
            "blast_radius_evidence_complete": True,
            "feature_provenance": {
                "api_changes": {"feature": "api_changes", "value": 0, "source": "openapi_diff", "status": "complete"},
                "downstream_count": {"feature": "downstream_count", "value": 0, "source": "docker_compose", "status": "complete"},
                "blast_radius": {"feature": "blast_radius", "value": 0, "source": "derived", "status": "complete"},
            },
        }

    monkeypatch.setattr(runner_phase3, "get_phase2_features", _fake_p2)

    now_iso = datetime.now(timezone.utc).isoformat()
    build_fail_ev = {
        "schema_version": "1.0",
        "job_id": "job-bf",
        "workflow_run_id": 12345,
        "external_repo": "org/repo",
        "pr_number": 5,
        "expected_sha": "a" * 40,
        "actual_sha": "a" * 40,
        "sha_verified": True,
        "service_name": "orders",
        "build_status": "build_failed",
        "runtime_status": "not_run",
        "kubernetes_available": False,
        "missing_evidence_reasons": ["build_failed"],
        "timestamps": {"started_at": now_iso, "completed_at": now_iso},
        "telemetry": {
            "resourceSpans": [],
            "http_probes": {"discovered": 0, "tested": 0, "failed": 0, "scope": "unavailable"},
        },
        "field_completeness": {"otel_spans": False, "error_rate_pct": False},
    }
    res_bf = runner_phase3.complete_runner_phase3_job("job-bf", build_fail_ev, complete_github_check=False)
    assert len(seen_cache) == 1
    assert isinstance(seen_cache[0], RepoScanCache)
    assert res_bf["decision"] == "HIGH_RISK"
    assert classify_check_outcome(saved_runs[-1])[0] == "failure"
    assert set(MODEL_FEATURES).issubset(saved_runs[-1]["feature_provenance"].keys())


def test_priority1_coupling_index_ml_vs_advisory_contract():
    from app.core.config import compute_advisory_coupling_index
    from app.ml.scorer import predict_cscore

    commit_freq = 16.0
    co_deploy_rate = 0.375
    assert compute_advisory_coupling_index(commit_freq, co_deploy_rate) == 0.521
    ml_coupling = round(commit_freq * co_deploy_rate, 4)
    assert ml_coupling == 6.0

    pred = predict_cscore({
        **_valid_features(),
        "commit_freq": commit_freq,
        "co_deploy_rate": co_deploy_rate,
    })
    assert pred["ml_coupling_index"] == 6.0
    assert pred["advisory_coupling_index"] == 0.521
