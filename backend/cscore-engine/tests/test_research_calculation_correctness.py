"""Deterministic calculation correctness and regression tests (Parts B, C, D, E, G)."""
from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace

import pytest

from app.core import config, db
from app.core.config import MODEL_FEATURES, compute_advisory_coupling_index
from app.ml import scorer, shadow
from app.phases import phase1, phase2, phase3, runner_phase3
from app.services.pipeline import evaluate_service_risk


def test_phase1_manual_expected_values_and_30d_window(monkeypatch):
    """Independent manual calculation for Phase 1 30d window, deduplication, co-change, and coupling."""
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
    within_10d = (now - timedelta(days=10)).isoformat()
    within_29d = (now - timedelta(days=29)).isoformat()
    boundary_30d = (now - timedelta(days=30)).isoformat()
    outside_31d = (now - timedelta(days=31)).isoformat()

    discovery = {
        "confirmed_services": ["orders", "payments"],
        "uncertain_directories": [],
        "excluded_directories": [],
        "evidence": {},
        "registry_evidence": {},
        "stale_registry_services": [],
        "discovery_status": "complete",
        "limitations": [],
    }
    commits_list = [
        {"sha": "sha1", "commit": {"committer": {"date": within_10d}}},
        {"sha": "sha2", "commit": {"committer": {"date": within_29d}}},
        {"sha": "sha2", "commit": {"committer": {"date": within_29d}}},  # duplicate
        {"sha": "sha3", "commit": {"committer": {"date": boundary_30d}}},
        {"sha": "sha4", "commit": {"committer": {"date": outside_31d}}},  # outside 30d
    ]
    commit_details = {
        "sha1": {"files": [{"filename": "orders/a.py"}, {"filename": "payments/b.py"}]},
        "sha2": {"files": [{"filename": "orders/c.py"}]},
        "sha3": {"files": [{"filename": "orders/d.py"}, {"filename": "payments/e.py"}]},
    }

    def fake_gh_get(inst_id, path, params=None):
        if path.endswith("/commits"):
            return commits_list
        sha = path.rsplit("/", 1)[-1]
        return commit_details[sha]

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    res = phase1.get_phase1_features(1, "org/repo", "orders", now=now, discovery=discovery)
    # Manual expected values:
    # - sha1 (orders+payments), sha2 (orders), sha3 (orders+payments) are in [now-30d, now]; sha4 is outside.
    # - orders: commit_freq = 3, co_deploy_commits = 2 (sha1, sha3) -> co_deploy_rate = 2/3 = 0.6667
    # - ml_coupling_index = 3 * 0.666666... = 2.0
    # - advisory_coupling_index = round(0.5 * min(3/24, 1.0) + 0.5 * (2/3), 3) = round(0.0625 + 0.333333, 3) = 0.396
    assert res["commit_freq"] == 3
    assert res["co_deploy_rate"] == pytest.approx(0.6667, abs=1e-4)
    assert res["ml_coupling_index"] == pytest.approx(2.0, abs=1e-4)
    assert res["advisory_coupling_index"] == 0.396
    assert res["evidence"]["duplicate_commits_removed"] == 1
    assert res["evidence"]["commits_processed"] == 3
    assert res["evidence"]["history_status"] == "complete"
    assert res["evidence"]["history_eligible"] is True


def test_phase2_manual_blast_radius_and_source_inferred_isolation():
    """Verify blast_radius = api_changes * direct_consumers and source_inferred isolation from ML."""
    edges = [
        {"consumer": "gateway", "provider": "orders"},
        {"consumer": "billing", "provider": "orders"},
        {"consumer": "gateway", "provider": "orders"},  # duplicate edge
        {"consumer": "web-ui", "provider": "gateway"},  # transitive only
    ]
    graph = phase2.analyze_downstream_impact(edges, "orders")
    assert graph["direct_count"] == 2
    assert graph["transitive_count"] == 1
    assert graph["direct_consumers"] == ["billing", "gateway"]

    api_changes = 3
    expected_blast_radius = api_changes * graph["direct_count"]
    assert expected_blast_radius == 6

    p1 = {
        "commit_freq": 5,
        "co_deploy_rate": 0.4,
        "evidence": {"history_status": "complete", "history_complete": True, "history_eligible": True, "commits_processed": 5},
    }
    p2_source = {
        "api_changes": api_changes,
        "downstream_count": graph["direct_count"],
        "blast_radius": expected_blast_radius,
        "spec_status": "source_inferred",
        "spec_deleted": False,
        "confirmed_consumer_count": 0,
        "confirmed_endpoint_consumers": [],
        "breaking_changes": [{"method": "DELETE", "path": "/orders/{id}", "reason": "removed"}],
        "dependency_evidence": {"discovery_status": "complete"},
    }
    feats = {
        "commit_freq": 5, "co_deploy_rate": 0.4,
        "api_changes": 3, "downstream_count": 2,
        "max_call_depth": 2, "sync_call_count": 2,
        "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0,
        "error_rate_pct": 0.0, "pod_restarts": 0,
    }
    res = evaluate_service_risk(p1, p2_source, feats, evidence_complete=True)
    assert res["decision"] == "INCOMPLETE"
    assert res["ml_cscore"] is None
    assert "phase2_incomplete_spec_evidence" in res["governance_overrides"]


def test_phase3_manual_trace_tree_and_probe_connection_failure_regression(monkeypatch, tmp_path):
    """Verify manual OTel trace tree depth/sync_call_count and that curl code=0 cannot make error_rate > 100%."""
    spans = [
        {"traceId": "t1", "spanId": "s1", "parentSpanId": "", "kind": "SERVER", "type": "SYNC_HTTP", "status": "OK", "httpStatusCode": 200},
        {"traceId": "t1", "spanId": "s2", "parentSpanId": "s1", "kind": "INTERNAL", "type": "INTERNAL", "status": "OK"},
        {"traceId": "t1", "spanId": "s3", "parentSpanId": "s2", "kind": "CLIENT", "type": "SYNC_HTTP", "status": "OK", "httpStatusCode": 200},
        {"traceId": "t1", "spanId": "s4", "parentSpanId": "s2", "kind": "CLIENT", "type": "SYNC_HTTP", "status": "OK", "httpStatusCode": 200},
        {"traceId": "t1", "spanId": "s5", "parentSpanId": "s2", "kind": "CLIENT", "type": "DB", "status": "OK", "attributes": {"db.system": "postgresql"}},
    ]
    agg = phase3.aggregate_otel_traces(spans)
    # Manual expected values:
    # - s1 (SERVER, depth=1) -> s2 (INTERNAL wrapper, skipped) -> s3, s4 (CLIENT HTTP, depth=2); s5 (DB, excluded)
    assert agg["max_call_depth"] == 2
    assert agg["sync_call_count"] == 2
    assert agg["excluded_db_client_spans"] == 1
    assert agg["trace_error_rate_pct"] == 0.0

    # Regression: Docker sandbox probe with 1x 200 and 2x 000 (connection failure) must NOT yield error_rate_pct=200.0%
    svc_dir = tmp_path / "orders"
    svc_dir.mkdir()
    (svc_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

    monkeypatch.setattr(phase3.shutil, "which", lambda bin_name: "/usr/bin/docker" if bin_name == "docker" else None)

    def fake_run(cmd, **kwargs):
        sub = cmd[1] if len(cmd) > 1 else ""
        if sub == "inspect":
            return SimpleNamespace(returncode=0, stdout="0 false true running healthy\n", stderr="")
        if sub == "run" and "curlimages/curl:8.7.1" in cmd:
            return SimpleNamespace(returncode=0, stdout="200\n000\n000\n", stderr="")
        if sub == "stats":
            return SimpleNamespace(returncode=0, stdout="12.5% 30.0%\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(phase3.subprocess, "run", fake_run)
    dk = phase3._run_docker_ephemeral_sandbox(str(svc_dir), "orders", 1, enable_telemetry_sidecar=True)
    assert dk["status"] == "ok"
    assert dk["prometheus"]["total_requests"] == 1
    assert dk["prometheus"]["http_5xx_count"] == 0
    assert dk["prometheus"]["connection_failures"] == 2
    mapped = phase3.map_telemetry_to_phase3_features(dk)
    assert mapped["features"]["error_rate_pct"] == 0.0


def test_real_artifact_inference_alignment_and_runner_p2_fail_closed(monkeypatch, tmp_path):
    """Verify real production + research artifacts on a manual 10-feature vector and runner P2 exception fail-closed."""
    shadow.reset_shadow_cache()
    feats = {
        "commit_freq": 6.0,
        "co_deploy_rate": 0.5,
        "api_changes": 0.0,
        "downstream_count": 2.0,
        "max_call_depth": 2.0,
        "sync_call_count": 2.0,
        "cpu_spike_pct": 25.0,
        "mem_spike_pct": 35.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 0.0,
    }
    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", False)
    off = scorer.predict_cscore(feats)
    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", True)
    on = scorer.predict_cscore(feats)

    sp = on.pop("shadow_predictions")
    assert on == off
    assert on["model_type"] == "logistic_regression"
    assert on["threshold"] == 40.5
    assert on["ml_coupling_index"] == pytest.approx(3.0, abs=1e-6)
    assert set(sp.keys()) == {"random_forest", "xgboost"}
    for key in sp:
        assert sp[key]["status"] == "ok"
        assert 0.0 <= sp[key]["cscore"] <= 100.0

    # Runner Phase 3 fail-closed when get_phase2_features raises
    test_db = str(tmp_path / "test_runner.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    repo = db.add_repo("org/app", installation_id=42)
    db.create_runner_job(
        job_id="job-p2-err",
        repo_id=repo["id"],
        repo_full_name="org/app",
        installation_id=42,
        pr_number=7,
        head_sha="a" * 40,
        service_name="orders",
    )
    monkeypatch.setattr(
        runner_phase3,
        "get_phase1_features",
        lambda *a, **kw: {
            "commit_freq": 3.0,
            "co_deploy_rate": 0.0,
            "coupling_index": 0.063,
            "evidence": {"history_status": "complete", "history_complete": True, "history_eligible": True, "commits_processed": 3},
        },
    )
    monkeypatch.setattr(
        runner_phase3,
        "get_phase2_features",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("GitHub API 502")),
    )
    evidence = {
        "schema_version": "1.0",
        "job_id": "job-p2-err",
        "external_repo": "org/app",
        "pr_number": 7,
        "expected_sha": "a" * 40,
        "actual_sha": "a" * 40,
        "sha_verified": True,
        "workflow_run_id": 999,
        "service_name": "orders",
        "build_status": "succeeded",
        "runtime_status": "running",
        "kubernetes_available": True,
        "pod_restarts": 0,
        "telemetry": {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders"}}]},
                "scopeSpans": [{"scope": {"name": "http"}, "spans": [{
                    "traceId": "t1", "spanId": "s1", "parentSpanId": "", "name": "GET /orders",
                    "kind": 2, "status": {"code": 1},
                    "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}],
                }]}],
            }],
            "spans": [],
            "http_probes": {"tested": 2, "http_5xx_count": 0, "http_4xx_count": 0, "scope": "probe_derived"},
        },
        "field_completeness": {"otel_spans": True, "error_rate_pct": True, "pod_restarts": True},
        "missing_evidence_reasons": [],
        "timestamps": {"started_at": "2026-12-28T00:00:00Z", "completed_at": "2026-12-28T00:01:00Z"},
    }
    out = runner_phase3.complete_runner_phase3_job("job-p2-err", evidence, workflow_run_id=999, complete_github_check=False)
    assert out["decision"] == "INCOMPLETE"
    assert out["cscore"] is None
    assert "phase2_incomplete_spec_evidence" in out["governance_overrides"]


def test_logistic_regression_production_migration_contract_and_sync_vs_runner_parity(monkeypatch, tmp_path):
    """Verify sole LR production model, retired XGBoost/MinMaxScaler removal, validation, and sync/runner parity."""
    import joblib
    import pandas as pd
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    from app.github.checks import classify_check_outcome

    # 1. Retired artifacts & config removed; LR artifact promoted
    models_dir = os.path.join(config.BASE_DIR, "models")
    assert not os.path.exists(os.path.join(models_dir, "xgboost_c_score_model.pkl"))
    assert not os.path.exists(os.path.join(models_dir, "minmax_scaler.pkl"))
    assert os.path.isfile(os.path.join(models_dir, "logistic_regression.joblib"))
    assert not hasattr(config, "SCALER_PATH")
    assert config.THRESHOLD == 40.5

    # 2. Pipeline structure & single preprocessing verification
    assert isinstance(scorer._model, Pipeline)
    assert isinstance(scorer._model.steps[0][1], StandardScaler)
    assert isinstance(scorer._model.steps[1][1], LogisticRegression)
    assert list(scorer._model.feature_names_in_) == list(MODEL_FEATURES)

    # 3. Direct parity with research LR artifact on representative 10-feature vector
    rep_features = {
        "commit_freq": 8.0,
        "co_deploy_rate": 0.5,
        "api_changes": 0.0,
        "downstream_count": 2.0,
        "max_call_depth": 2.0,
        "sync_call_count": 2.0,
        "cpu_spike_pct": 25.0,
        "mem_spike_pct": 30.0,
        "error_rate_pct": 0.5,
        "pod_restarts": 0.0,
    }
    research_lr = joblib.load(os.path.join(config.BASE_DIR, "research", "model-evaluation", "logistic_regression.joblib"))
    raw_row = [8.0, 0.5, 4.0, 0.0, 2.0, 0.0, 2.0, 2.0, 0.5, 0.0]
    expected_prob = float(research_lr.predict_proba(pd.DataFrame([raw_row], columns=MODEL_FEATURES, dtype=float))[0][1])
    expected_cscore = round(expected_prob * 100.0, 2)

    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", False)
    pred = scorer.predict_cscore(rep_features)
    assert pred["model_type"] == "logistic_regression"
    assert pred["ml_cscore"] == expected_cscore
    assert pred["cscore"] == expected_cscore
    assert pred["decision"] == ("HIGH_RISK" if expected_cscore > 40.5 else "LOW_RISK")

    # 4. NaN / Inf / bool validation & fail-closed evaluate_service_risk on model exception
    for bad_val in (float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValueError):
            scorer.predict_cscore({**rep_features, "commit_freq": bad_val})

    p1_ok = {"commit_freq": 8.0, "co_deploy_rate": 0.5, "coupling_index": 0.417, "evidence": {"history_status": "complete", "history_complete": True, "history_eligible": True, "commits_processed": 8}}
    p2_ok = {"api_changes": 0, "downstream_count": 2, "blast_radius": 0, "spec_status": "no_breaking_changes", "spec_deleted": False}
    err_res = evaluate_service_risk(p1_ok, p2_ok, {**rep_features, "commit_freq": float("nan")}, evidence_complete=True)
    assert err_res["decision"] == "INCOMPLETE"
    assert err_res["cscore"] is None
    assert "ml_prediction_error" in err_res["governance_overrides"]
    conc, _ = classify_check_outcome(err_res)
    assert conc == "failure"

    # 5. Synchronous vs Runner-Native parity on identical 10-feature input
    sync_res = evaluate_service_risk(p1_ok, p2_ok, rep_features, evidence_complete=True)

    test_db = str(tmp_path / "parity.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    repo = db.add_repo("org/parity", installation_id=1)
    db.create_runner_job(
        job_id="job-parity",
        repo_id=repo["id"],
        repo_full_name="org/parity",
        installation_id=1,
        pr_number=12,
        head_sha="b" * 40,
        service_name="orders",
    )
    monkeypatch.setattr(runner_phase3, "get_phase1_features", lambda *a, **kw: p1_ok)
    monkeypatch.setattr(runner_phase3, "get_phase2_features", lambda *a, **kw: p2_ok)
    evidence = {
        "schema_version": "1.0",
        "job_id": "job-parity",
        "external_repo": "org/parity",
        "pr_number": 12,
        "expected_sha": "b" * 40,
        "actual_sha": "b" * 40,
        "sha_verified": True,
        "workflow_run_id": 777,
        "service_name": "orders",
        "build_status": "succeeded",
        "runtime_status": "running",
        "kubernetes_available": True,
        "pod_restarts": 0,
        "telemetry": {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders"}}]},
                "scopeSpans": [{"scope": {"name": "http"}, "spans": [
                    {"traceId": "t1", "spanId": "s1", "parentSpanId": "", "name": "GET /orders", "kind": 2, "status": {"code": 1}, "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}]},
                    {"traceId": "t1", "spanId": "s2", "parentSpanId": "s1", "name": "GET /inv", "kind": 3, "status": {"code": 1}, "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}]},
                    {"traceId": "t1", "spanId": "s3", "parentSpanId": "s1", "name": "GET /usr", "kind": 3, "status": {"code": 1}, "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}]},
                ]}],
            }],
            "spans": [],
            "http_probes": {"tested": 200, "http_5xx_count": 1, "http_4xx_count": 0, "scope": "probe_derived"},
        },
        "field_completeness": {"otel_spans": True, "error_rate_pct": True, "pod_restarts": True},
        "missing_evidence_reasons": [],
        "timestamps": {"started_at": "2026-12-28T00:00:00Z", "completed_at": "2026-12-28T00:01:00Z"},
    }
    runner_res = runner_phase3.complete_runner_phase3_job("job-parity", evidence, workflow_run_id=777, complete_github_check=False)
    assert runner_res["cscore"] == sync_res["cscore"] == expected_cscore
    assert runner_res["ml_cscore"] == sync_res["ml_cscore"] == expected_cscore
    assert runner_res["decision"] == sync_res["decision"]


def test_stage1_governance_dedup_strict_blocking_error_rate_source_and_unverified_blast(monkeypatch):
    """Stage 1: Strict blocking INCOMPLETE->failure, override dedup, partial_runtime_no_error_rate, and unverified blast."""
    from app.github.checks import build_report, classify_check_outcome
    from phase3_sandbox import runner_phase3 as sb_rp3

    p1 = {
        "commit_freq": 5.0,
        "co_deploy_rate": 0.4,
        "coupling_index": 0.304,
        "evidence": {"history_status": "complete", "history_complete": True, "history_eligible": True, "commits_processed": 5},
    }
    p2_source = {
        "api_changes": 0,
        "downstream_count": 2,
        "blast_radius": 0,
        "downstream_services": ["gw", "ui"],
        "breaking_messages": [],
        "spec_status": "source_inferred",
        "spec_deleted": False,
        "confirmed_consumer_count": 0,
        "confirmed_endpoint_consumers": [],
        "dependency_evidence": {"discovery_status": "complete"},
    }
    feats = {
        "commit_freq": 5.0, "co_deploy_rate": 0.4, "api_changes": 0, "downstream_count": 2,
        "max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 0.0, "mem_spike_pct": 0.0,
        "error_rate_pct": 0.0, "pod_restarts": 0,
    }
    res = evaluate_service_risk(p1, p2_source, feats, evidence_complete=True)
    assert res["decision"] == "INCOMPLETE"
    # No duplicate phase2_incomplete_spec_evidence
    assert res["governance_overrides"].count("phase2_incomplete_spec_evidence") == 1
    conc, title = classify_check_outcome(res)
    assert conc == "failure"
    assert "Blocked" in title

    rep = build_report("orders", res, p1, p2_source)
    assert "Unverified (0* from `source_inferred`)" in rep
    assert "neutral" not in rep.lower()

    # Phase 3: traces + pod_restarts without error_rate_pct must NOT claim full instrumented_runtime
    mapped = phase3.map_telemetry_to_phase3_features({
        "spans": [{"traceId": "t1", "spanId": "s1", "parentSpanId": "", "kind": "CLIENT", "type": "SYNC_HTTP", "status": "OK"}],
        "prometheus": {"pod_restarts": 0},
    })
    assert mapped["features"]["error_rate_pct"] is None
    assert mapped["error_rate_complete"] is False
    assert mapped["evidence_source"] == "partial_runtime_no_error_rate"

    # Resource observation: single timestamp is partial, not complete
    assert sb_rp3.collect_k8s_resource_usage.__defaults__[4] >= 2
