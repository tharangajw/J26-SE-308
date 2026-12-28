"""Regression tests for P0.1 GitHub Check conclusion policy and P0.2 multi-service batch report isolation."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core import db
from app.github.checks import classify_check_outcome
from app.main import app
from app.phases import runner_phase3 as backend_rp3
from app.services import pipeline


def _runner_ev(job_id, service_name, pr_number=23, **overrides):
    ev = {
        "schema_version": "1.0",
        "job_id": job_id,
        "external_repo": "tharangajw/spring-petclinic-microservices",
        "pr_number": pr_number,
        "expected_sha": "c" * 40,
        "actual_sha": "c" * 40,
        "sha_verified": True,
        "workflow_run_id": 52108934272,
        "service_name": service_name,
        "technology": "java-maven",
        "adapter_version": "2.0.0",
        "build_strategy": "paketo_buildpacks",
        "execution_environment": "ephemeral_kind_kubernetes",
        "build_status": "succeeded",
        "runtime_status": "running",
        "telemetry": {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service_name}}]},
                "scopeSpans": [{"spans": [{
                    "traceId": "t1", "spanId": "s1", "parentSpanId": "",
                    "name": "GET /visits", "kind": "SPAN_KIND_SERVER",
                    "startTimeUnixNano": 1_000_000, "endTimeUnixNano": 5_000_000,
                    "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}],
                }]}],
            }],
            "spans": [],
            "http_probes": {"tested": 3, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": 0.0, "scope": "probe_derived"},
            "cpu_spike_pct": 25.0,
            "mem_spike_pct": 30.0,
        },
        "kubernetes_available": True,
        "pod_restarts": 0,
        "pod_restarts_source": "kubernetes_api",
        "pod_restarts_collected_at": "2026-12-27T12:36:00+00:00",
        "field_completeness": {"otel_spans": True, "cpu_spike_pct": True, "mem_spike_pct": True, "error_rate_pct": True, "pod_restarts": True},
        "missing_evidence_reasons": [],
        "timestamps": {"started_at": "2026-12-27T12:31:00+00:00", "completed_at": "2026-12-27T12:37:00+00:00"},
    }
    ev.update(overrides)
    return ev


def test_github_conclusion_policy_all_categories(monkeypatch, tmp_path):
    """P0.1: Verify exact GitHub Check conclusion mapping across all result/failure categories."""
    assert classify_check_outcome({"decision": "LOW_RISK", "cscore": 7.5})[0] == "success"
    assert classify_check_outcome({"decision": "HIGH_RISK", "cscore": 37.7})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "governance_overrides": ["incomplete_phase3_evidence"]})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "governance_overrides": ["phase2_incomplete_spec_evidence"]})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "validation_failed": True, "governance_overrides": ["runner_validation_failed"], "phase3_error": "actual_sha does not match"})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "governance_overrides": ["runner_job_timeout"], "errors": ["runner_job_timeout"]})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "governance_overrides": ["runner_dispatch_failed"], "phase3_error": "502"})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "build_status": "build_failed", "governance_overrides": ["incomplete_phase3_evidence"]})[0] == "failure"
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None, "phase3_status": "startup_timeout", "governance_overrides": ["incomplete_phase3_evidence"]})[0] == "failure"
    # Unclassified INCOMPLETE must fail closed, not become neutral
    assert classify_check_outcome({"decision": "INCOMPLETE", "cscore": None})[0] == "failure"

    # Callback authentication failure -> 401/403
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "pol.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)
    db.create_runner_job(
        job_id="j-auth", repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
        installation_id=1, pr_number=23, head_sha="c" * 40, service_name="visits-service",
        check_id=900, status="dispatched",
    )
    from app.api import telemetry as telemetry_api
    monkeypatch.setattr(telemetry_api, "RUNNER_CALLBACK_SECRET", "top-secret")
    client = TestClient(app)
    r = client.post("/api/phase3/runner/complete", json={"job_id": "j-auth", "evidence": {}}, headers={"x-cscore-runner-secret": "wrong"})
    assert r.status_code in (401, 403)

    # SHA mismatch / invalid artifact -> failure via complete_runner_phase3_job
    db.create_runner_job(
        job_id="j-sha", repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
        installation_id=1, pr_number=23, head_sha="c" * 40, service_name="visits-service",
        check_id=901, status="dispatched",
    )
    bad_ev = _runner_ev("j-sha", "visits-service", actual_sha="d" * 40, sha_verified=False)
    checks = []
    with patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)):
        out = backend_rp3.complete_runner_phase3_job("j-sha", bad_ev)
    assert out["decision"] == "INCOMPLETE"
    assert checks[0][3] == "failure"
    assert "Validation Failed" in checks[0][4]


def test_multiservice_precedence_and_p1_p2_isolation(monkeypatch, tmp_path):
    """P0.2: Each service retains its own P1/P2 metrics regardless of completion order, and precedence is enforced."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ms.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)

    p1_map = {
        "spring-petclinic-customers-service": {"commit_freq": 9.0, "co_deploy_rate": 1.0, "coupling_index": 0.688},
        "spring-petclinic-visits-service": {"commit_freq": 22.0, "co_deploy_rate": 0.4091, "coupling_index": 0.663},
    }
    p2_map = {
        "spring-petclinic-customers-service": {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []},
        "spring-petclinic-visits-service": {"api_changes": 1, "downstream_count": 2, "blast_radius": 2, "downstream_services": ["api-gateway", "admin-server"], "breaking_messages": ["removed GET /visits"]},
    }

    # Case 1: Equal-priority INCOMPLETE + INCOMPLETE (customers finishes first, visits finishes last)
    for jid, svc in (("j-c1", "spring-petclinic-customers-service"), ("j-v1", "spring-petclinic-visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=23, head_sha="c" * 40, service_name=svc,
            check_id=1001, batch_id="batch-eq", status="dispatched",
        )

    ev_c1 = _runner_ev("j-c1", "spring-petclinic-customers-service")
    ev_c1["telemetry"]["http_probes"] = {"tested": 0, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": None}
    ev_c1["field_completeness"]["error_rate_pct"] = False

    ev_v1 = _runner_ev("j-v1", "spring-petclinic-visits-service")
    ev_v1["telemetry"]["http_probes"] = {"tested": 0, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": None}
    ev_v1["field_completeness"]["error_rate_pct"] = False

    checks = []
    with patch("app.phases.runner_phase3.get_phase1_features", side_effect=lambda inst, fn, svc, **kw: p1_map[svc]), \
         patch("app.phases.runner_phase3.get_phase2_features", side_effect=lambda inst, fn, svc, *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)), \
         patch("app.phases.runner_phase3.update_check_progress"):
        backend_rp3.complete_runner_phase3_job("j-c1", ev_c1)
        backend_rp3.complete_runner_phase3_job("j-v1", ev_v1)

    assert len(checks) == 1
    assert checks[0][3] == "failure"
    report = checks[0][5]
    assert "spring-petclinic-customers-service" in report
    assert "spring-petclinic-visits-service" in report
    # Distinct P1 metrics preserved per service
    assert "| `spring-petclinic-customers-service` | INCOMPLETE | N/A | 0.688 | 0 |" in report
    assert "| `spring-petclinic-visits-service` | INCOMPLETE | N/A | 0.663 | 0 |" in report

    # Case 2: HIGH_RISK (visits) + INCOMPLETE (customers) -> overall failure (never hidden)
    for jid, svc in (("j-c2", "spring-petclinic-customers-service"), ("j-v2", "spring-petclinic-visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=24, head_sha="d" * 40, service_name=svc,
            check_id=1002, batch_id="batch-hr", status="dispatched",
        )
    ev_c2 = _runner_ev("j-c2", "spring-petclinic-customers-service", pr_number=24, expected_sha="d" * 40, actual_sha="d" * 40)
    ev_c2["telemetry"]["http_probes"] = {"tested": 0, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": None}
    ev_c2["field_completeness"]["error_rate_pct"] = False
    ev_v2 = _runner_ev("j-v2", "spring-petclinic-visits-service", pr_number=24, expected_sha="d" * 40, actual_sha="d" * 40)

    checks.clear()
    with patch("app.phases.runner_phase3.get_phase1_features", side_effect=lambda inst, fn, svc, **kw: p1_map[svc]), \
         patch("app.phases.runner_phase3.get_phase2_features", side_effect=lambda inst, fn, svc, *a, **kw: p2_map[svc]), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)), \
         patch("app.phases.runner_phase3.post_pr_comment"), \
         patch("app.phases.runner_phase3.update_check_progress"):
        # Complete visits (HIGH_RISK) first, customers (INCOMPLETE) second
        backend_rp3.complete_runner_phase3_job("j-v2", ev_v2)
        backend_rp3.complete_runner_phase3_job("j-c2", ev_c2)
    assert len(checks) == 1
    assert checks[0][3] == "failure"
    assert "| `spring-petclinic-visits-service` | HIGH_RISK |" in checks[0][5]
    assert "| `spring-petclinic-customers-service` | INCOMPLETE |" in checks[0][5]

    # Case 3: LOW_RISK + LOW_RISK -> overall success
    for jid, svc in (("j-c3", "spring-petclinic-customers-service"), ("j-v3", "spring-petclinic-visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=25, head_sha="e" * 40, service_name=svc,
            check_id=1003, batch_id="batch-ok", status="dispatched",
        )
    checks.clear()
    with patch("app.phases.runner_phase3.get_phase1_features", side_effect=lambda inst, fn, svc, **kw: p1_map[svc]), \
         patch("app.phases.runner_phase3.get_phase2_features", side_effect=lambda inst, fn, svc, *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)), \
         patch("app.phases.runner_phase3.update_check_progress"):
        backend_rp3.complete_runner_phase3_job("j-c3", _runner_ev("j-c3", "spring-petclinic-customers-service", pr_number=25, expected_sha="e" * 40, actual_sha="e" * 40))
        backend_rp3.complete_runner_phase3_job("j-v3", _runner_ev("j-v3", "spring-petclinic-visits-service", pr_number=25, expected_sha="e" * 40, actual_sha="e" * 40))
    assert len(checks) == 1
    assert checks[0][3] == "success"


def test_concurrent_batch_callbacks_preserve_metadata_and_finalize_once(monkeypatch, tmp_path):
    """P0.2: Concurrent callbacks on the same batch finalize exactly once and preserve each job's own metadata."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "conc.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)
    for jid, svc in (("j-par-1", "customers-service"), ("j-par-2", "visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=26, head_sha="f" * 40, service_name=svc,
            check_id=1004, batch_id="batch-par", status="dispatched",
        )

    barrier = Barrier(2)
    checks = []

    def _run_one(jid, svc):
        ev = _runner_ev(jid, svc, pr_number=26, expected_sha="f" * 40, actual_sha="f" * 40)
        barrier.wait(timeout=5)
        return backend_rp3.complete_runner_phase3_job(jid, ev)

    with patch("app.phases.runner_phase3.get_phase1_features", side_effect=lambda inst, fn, svc, **kw: {"commit_freq": 5.0 if svc == "customers-service" else 15.0, "co_deploy_rate": 0.2, "coupling_index": 0.2 if svc == "customers-service" else 0.4}), \
         patch("app.phases.runner_phase3.get_phase2_features", return_value={"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)), \
         patch("app.phases.runner_phase3.update_check_progress"):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run_one, "j-par-1", "customers-service")
            f2 = pool.submit(_run_one, "j-par-2", "visits-service")
            f1.result()
            f2.result()

    assert len(checks) == 1
    assert checks[0][3] == "success"
    rj1 = json.loads(db.get_runner_job("j-par-1")["result_json"])
    rj2 = json.loads(db.get_runner_job("j-par-2")["result_json"])
    assert rj1["p1"]["coupling_index"] == 0.2
    assert rj2["p1"]["coupling_index"] == 0.4
    assert sum(1 for r in (rj1, rj2) if r.get("_batch_finalized")) == 1
