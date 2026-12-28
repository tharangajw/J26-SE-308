"""Regression tests for central runner callback finalization & nested Python support."""
from datetime import datetime, timezone
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _base_job(job_id: str = "job-1") -> dict:
    return {
        "job_id": job_id,
        "repo_id": 623,
        "installation_id": 169315343,
        "repo_full_name": "tharangajw/flask-microservices-api",
        "pr_number": 1,
        "head_sha": "a" * 40,
        "base_branch": "main",
        "base_sha": "b" * 40,
        "service_name": "services/order_service",
        "status": "dispatched",
        "batch_id": "batch-1",
        "check_id": 161885784283,
    }


def _make_ev(job_id: str = "job-1", *, complete: bool = True, build_status: str = "built", runtime_status: str = "running") -> dict:
    now = datetime.now(timezone.utc).isoformat()
    spans = []
    if complete:
        spans = [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "services/order_service"}}]},
            "scopeSpans": [{"spans": [{
                "traceId": "t1", "spanId": "s1", "parentSpanId": "",
                "name": "GET /orders", "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": 1000000, "endTimeUnixNano": 2000000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            }]}],
        }]
    return {
        "schema_version": "1.0",
        "job_id": job_id,
        "workflow_run_id": 52341683711,
        "external_repo": "tharangajw/flask-microservices-api",
        "pr_number": 1,
        "expected_sha": "a" * 40,
        "actual_sha": "a" * 40,
        "sha_verified": True,
        "service_name": "services/order_service",
        "build_status": build_status,
        "runtime_status": runtime_status,
        "kubernetes_available": complete,
        "pod_restarts": 0 if complete else None,
        "missing_evidence_reasons": [] if complete else ["unsupported_technology"],
        "timestamps": {"started_at": now, "completed_at": now},
        "telemetry": {
            "resourceSpans": spans,
            "http_probes": {"tested": 2 if complete else 0, "http_5xx_count": 0, "http_4xx_count": 0, "scope": "probe_derived"},
        },
        "field_completeness": {"otel_spans": complete, "error_rate_pct": complete, "pod_restarts": complete},
    }


def _patch_common(monkeypatch, runner_phase3, *, already_terminal: bool = False):
    finalized_checks = []
    saved_runs = []
    updated_jobs = []

    monkeypatch.setattr(runner_phase3.db, "get_runner_job", lambda jid: _base_job(jid))
    monkeypatch.setattr(runner_phase3.db, "update_runner_job", lambda jid, **kw: updated_jobs.append((jid, kw)))
    monkeypatch.setattr(runner_phase3.db, "save_canary_run", lambda **kw: None)
    monkeypatch.setattr(runner_phase3.db, "save_run", lambda *a, **kw: saved_runs.append(a))
    monkeypatch.setattr(runner_phase3.db, "finish_runner_job_and_claim_finalization", lambda *a, **kw: {
        "already_terminal": already_terminal,
        "claimed_finalization": not already_terminal,
        "peers": [],
        "job": {"result_json": '{"job_id":"job-1","decision":"INCOMPLETE","status":"completed"}'} if already_terminal else {},
    })
    monkeypatch.setattr(runner_phase3, "update_check_progress", lambda *a, **kw: None)
    monkeypatch.setattr(runner_phase3, "_finalize_batch_github_check", lambda job, res, p1, p2: finalized_checks.append((job["job_id"], res["decision"])))
    monkeypatch.setattr(runner_phase3, "get_phase1_features", lambda *a, **kw: {
        "commit_freq": 2.0, "co_deploy_rate": 0.0, "coupling_index": 0.0, "ml_coupling_index": 0.0,
        "evidence": {"history_status": "complete", "history_complete": True},
    })
    monkeypatch.setattr(runner_phase3, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [],
        "downstream_services": [], "spec_status": "no_breaking_changes", "blast_radius_evidence_complete": True,
        "feature_provenance": {
            "api_changes": {"feature": "api_changes", "value": 0, "source": "openapi_diff", "status": "complete"},
            "downstream_count": {"feature": "downstream_count", "value": 0, "source": "docker_compose", "status": "complete"},
            "blast_radius": {"feature": "blast_radius", "value": 0, "source": "derived", "status": "complete"},
        },
    })
    return finalized_checks, saved_runs, updated_jobs


def test_1_callback_succeeds_with_complete_evidence(monkeypatch):
    from app.core.config import MODEL_FEATURES
    from app.phases import runner_phase3

    checks, _, _ = _patch_common(monkeypatch, runner_phase3)
    res = runner_phase3.complete_runner_phase3_job("job-1", _make_ev(complete=True), complete_github_check=True)
    assert res["status"] == "completed"
    assert res["decision"] == "LOW_RISK"
    assert set(MODEL_FEATURES).issubset(res["feature_provenance"].keys())
    assert checks == [("job-1", "LOW_RISK")]


def test_2_and_6_incomplete_or_unsupported_tech_finalizes_failure(monkeypatch):
    from app.github.checks import classify_check_outcome
    from app.phases import runner_phase3

    checks, _, _ = _patch_common(monkeypatch, runner_phase3)
    ev = _make_ev(complete=False, build_status="unsupported_technology", runtime_status="not_run")
    res = runner_phase3.complete_runner_phase3_job("job-1", ev, complete_github_check=True)
    assert res["decision"] == "INCOMPLETE"
    assert checks == [("job-1", "INCOMPLETE")]
    assert classify_check_outcome(res)[0] == "failure"


def test_3_exception_during_mapping_triggers_safe_terminal_failure(monkeypatch):
    from app.phases import runner_phase3

    checks, _, _ = _patch_common(monkeypatch, runner_phase3)
    monkeypatch.setattr(runner_phase3, "map_runner_evidence_to_phase3", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    res = runner_phase3.complete_runner_phase3_job("job-1", _make_ev(complete=True), complete_github_check=True)
    assert res["status"] == "failed"
    assert res["decision"] == "INCOMPLETE"
    assert "runner_callback_processing_error" in res["governance_overrides"]
    assert checks == [("job-1", "INCOMPLETE")]


def test_4_duplicate_callback_is_idempotent(monkeypatch):
    from app.phases import runner_phase3

    checks, _, _ = _patch_common(monkeypatch, runner_phase3, already_terminal=True)
    res = runner_phase3.complete_runner_phase3_job("job-1", _make_ev(complete=True), complete_github_check=True)
    assert res["idempotent_replay"] is True
    assert checks == []


def test_5_github_check_finalization_failure_is_logged_and_recorded(monkeypatch):
    from app.phases import runner_phase3

    _, _, updated = _patch_common(monkeypatch, runner_phase3)
    monkeypatch.setattr(runner_phase3, "_finalize_batch_github_check", lambda *a: (_ for _ in ()).throw(RuntimeError("gh timeout")))
    res = runner_phase3.complete_runner_phase3_job("job-1", _make_ev(complete=True), complete_github_check=True)
    assert res["status"] == "completed"
    assert any("Check finalization error" in str(kw.get("error", "")) for _, kw in updated)


def test_7_8_9_10_nested_python_run_py_otel_and_cleanup(monkeypatch, tmp_path):
    from phase3_sandbox import runner_phase3 as sb_rp3

    svc_dir = tmp_path / "services" / "order_service"
    pkg_dir = svc_dir / "order_service"
    pkg_dir.mkdir(parents=True)
    (svc_dir / "requirements.txt").write_text("flask==3.0.0\nopentelemetry-instrumentation-flask==0.44b0\n", encoding="utf-8")
    (svc_dir / "run.py").write_text("from order_service import app\napp.run()\n", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text("from opentelemetry.instrumentation.flask import FlaskInstrumentor\nFlaskInstrumentor().instrument_app(app)\n", encoding="utf-8")

    # 7 & 9: Nested Python discovery + OTel detection inside nested package
    adapter = sb_rp3.detect_technology(svc_dir, service_name="services/order_service", workspace_root=tmp_path)
    assert adapter is not None
    assert adapter.name == "python-pip"
    assert adapter.otel_supported is True
    assert adapter.buildpack_env.get("CSCORE_PYTHON_ENTRY") == "run.py"

    # 8 & 10: build_paketo_image generates temporary Procfile and cleans up on timeout/failure
    monkeypatch.setattr(sb_rp3.shutil, "which", lambda cmd: "/usr/bin/pack" if cmd == "pack" else None)
    seen_paths = []

    def fake_pack(cmd, **kw):
        p_idx = cmd.index("--path") + 1
        bpath = cmd[p_idx]
        seen_paths.append(bpath)
        assert os.path.isfile(os.path.join(bpath, "Procfile"))
        assert "opentelemetry-instrument python run.py" in open(os.path.join(bpath, "Procfile"), encoding="utf-8").read()
        raise subprocess.TimeoutExpired(cmd, 10)

    monkeypatch.setattr(sb_rp3.subprocess, "run", fake_pack)
    ok, err = sb_rp3.build_paketo_image(svc_dir, "cscore-test:latest", adapter, workspace_root=tmp_path)
    assert ok is False
    assert err == "pack_build_timeout"
    assert len(seen_paths) == 1
    assert not os.path.exists(os.path.dirname(seen_paths[0]))
