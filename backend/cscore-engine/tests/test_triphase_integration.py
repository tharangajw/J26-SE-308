"""Comprehensive Tri-Phase integration, security, concurrency, and ML governance tests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import tempfile

os.environ["CSCORE_DB"] = os.path.join(tempfile.mkdtemp(), "test_triphase.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.core import db  # noqa: E402
from app.core.config import MODEL_FEATURES, THRESHOLD  # noqa: E402
from app.github import client as gh_client, webhook  # noqa: E402
from app.ml.scorer import predict_cscore  # noqa: E402
from app.main import app  # noqa: E402
from app.services import live_logs, pipeline  # noqa: E402

db.init_db()
test_client = TestClient(app)


def test_ml_scorer_explainability_and_slo_override():
    # Low-risk ML baseline overridden by Phase 3 pod_restarts SLO breach (>=2);
    # CPU/memory remain reporting-only and do not trigger SLO escalation.
    res = predict_cscore({
        "commit_freq": 1.0,
        "co_deploy_rate": 0.0,
        "api_changes": 0,
        "downstream_count": 0,
        "max_call_depth": 1,
        "sync_call_count": 0,
        "cpu_spike_pct": 95.0,
        "mem_spike_pct": 40.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 3,
    })
    assert res["ml_decision"] == "LOW_RISK"
    assert res["ml_cscore"] <= THRESHOLD
    assert res["decision"] == "HIGH_RISK"
    assert res["cscore"] > THRESHOLD
    assert "phase3_slo_breach_synthesis" in res["governance_overrides"]
    assert set(res["feature_contributions"].keys()) == set(MODEL_FEATURES)


def test_phase2_error_does_not_bypass_phase3(monkeypatch):
    repo = db.add_repo("org/p2-err-test")
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {
        "commit_freq": 2.0, "co_deploy_rate": 0.0, "coupling_index": 0.04,
        "evidence": {"history_status": "empty", "history_complete": True, "discovery_status": "complete"},
    })
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("oasdiff crash")))

    p3_called = []
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: (
        p3_called.append(kw["service"]) or {
            "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
            "evidence_complete": True,
            "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
            "normalized_spans": [], "prometheus_metrics": {},
        }
    ))

    res, _, p2 = pipeline.analyze_service(repo, "org/p2-err-test", 1, 10, "order-service", "main", "sha10")
    assert p3_called == ["order-service"]
    assert p2["spec_status"] == "comparison_error"
    assert res["decision"] == "INCOMPLETE"
    assert res["cscore"] is None
    assert "phase2_incomplete_spec_evidence" in res["governance_overrides"]


def test_github_check_failure_handled_gracefully(monkeypatch):
    repo = db.add_repo("org/gh-fail-test", installation_id=77)
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("GitHub 502")))
    monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {"confirmed_services": ["order-service"], "discovery_status": "complete", "uncertain_directories": [], "limitations": []})
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["order-service"])
    monkeypatch.setattr(pipeline, "collect_repo_history", lambda **kw: {
        "discovery": {"confirmed_services": ["order-service"], "discovery_status": "complete", "uncertain_directories": [], "limitations": []},
        "confirmed_set": {"order-service"}, "service_commits": {"order-service": {"c1"}},
        "commit_touched_services": {"c1": ["order-service"]}, "all_pairwise": [],
        "window_start": __import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        "window_end": __import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        "days": 30, "commits_examined": 1, "commits_processed": 1,
        "duplicate_commits_removed": 0, "invalid_timestamp_commits": 0, "root_only_commits": 0,
        "history_status": "complete", "history_complete": True, "errors": [], "limitations": [],
    })
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [],
    })
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
        "evidence_complete": True,
        "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 12.0, "mem_spike_pct": 22.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })

    pipeline.run_pipeline(repo, 11, "sha11", "main")
    logs = live_logs.get_live_logs("phase1")
    assert logs["engineStatus"] == "succeeded"
    assert logs["githubReportingStatus"] == "failed"
    assert logs["status"] == "reporting_failed"
    assert logs["result"]["decision"] == "LOW_RISK"


def test_webhook_fails_closed_when_secret_unset(monkeypatch):
    monkeypatch.setattr(webhook, "GITHUB_WEBHOOK_SECRET", "")
    body = b"{}"
    sig = "sha256=" + hmac.new(b"", body, hashlib.sha256).hexdigest()
    resp = test_client.post("/webhook/github", content=body, headers={"X-Hub-Signature-256": sig})
    assert resp.status_code == 401


def test_telemetry_api_key_enforcement():
    repo = db.add_repo("org/keyed-repo")
    api_key = db.create_api_key(repo["id"])

    payload = {
        "service_name": "order-service",
        "repo": "org/keyed-repo",
        "spans": [{"traceId": "t1", "spanId": "s1", "service": "order-service", "kind": "SERVER", "status": "OK"}],
        "prometheus": {"cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
    }
    # Missing API key on keyed repo -> 401
    r_missing = test_client.post("/v1/telemetry", json=payload)
    assert r_missing.status_code == 401

    # Invalid API key -> 401
    r_bad = test_client.post("/v1/telemetry", json=payload, headers={"X-Cscore-Api-Key": "wrong-key"})
    assert r_bad.status_code == 401

    # Valid API key -> 200 and repo_identity_verified=True
    r_ok = test_client.post("/v1/telemetry", json=payload, headers={"X-Cscore-Api-Key": api_key})
    assert r_ok.status_code == 200
    assert r_ok.json()["repo_identity_verified"] is True


def test_concurrent_live_logs_and_db_writes():
    live_logs.start_webhook_session(1, "org/concurrent", "abc1234", "opened")
    assert live_logs.get_live_logs("phase3")["logs"][0]["message"].startswith("[webhook]")

    repo = db.add_repo("org/concurrent-db")

    def worker(i: int):
        live_logs.add_log("phase3", f"msg-{i}")
        db.add_telemetry(repo["id"], "svc", "cpu_spike_pct", float(i))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(20)))

    assert len(live_logs.get_live_logs("phase3")["logs"]) == 21


def test_github_installation_token_caching(monkeypatch):
    gh_client._TOKEN_CACHE.clear()
    calls = []

    class FakeResp:
        def raise_for_status(self):
            pass
        def json(self):
            return {"token": "cached-tok"}

    monkeypatch.setattr(gh_client, "_app_jwt", lambda: "jwt")
    monkeypatch.setattr(gh_client.requests, "post", lambda *a, **kw: (calls.append(1) or FakeResp()))

    t1 = gh_client.get_installation_token(999)
    t2 = gh_client.get_installation_token(999)
    assert t1 == "cached-tok" and t2 == "cached-tok"
    assert len(calls) == 1


def test_coupling_definitions_and_log_odds_explainability():
    res = predict_cscore({
        "commit_freq": 10.0,
        "co_deploy_rate": 0.5,
        "api_changes": 0,
        "downstream_count": 0,
        "max_call_depth": 1,
        "sync_call_count": 0,
        "cpu_spike_pct": 15.0,
        "mem_spike_pct": 25.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 0,
    })
    assert res["ml_coupling_index"] == 5.0
    assert res["advisory_coupling_index"] == round(0.5 * (10.0 / 24.0) + 0.5 * 0.5, 3)
    assert res["contribution_space"] == "log_odds_margin"
    assert isinstance(res["ml_margin_bias"], float)


def test_phase3_internal_docker_otel_sidecar_and_cleanup(monkeypatch, tmp_path):
    import subprocess
    from app.phases import phase3

    svc_dir = tmp_path / "order-service"
    svc_dir.mkdir()
    (svc_dir / "Dockerfile").write_text("FROM alpine\n", encoding="utf-8")
    (svc_dir / "app.py").write_text("@app.get('/orders')\ndef orders(): pass\n", encoding="utf-8")

    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "/usr/bin/docker" if cmd == "docker" else None)
    monkeypatch.setattr(phase3.time, "sleep", lambda _: None)

    commands = []
    sample_otlp = json.dumps({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "order-service"}}]},
            "scopeSpans": [{"spans": [{
                "traceId": "tr-sbx", "spanId": "sp-1", "parentSpanId": "",
                "name": "GET /orders", "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": 1000000, "endTimeUnixNano": 5000000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            }]}],
        }]
    })

    def fake_run(cmd, **kw):
        commands.append(cmd)
        if cmd[:3] == ["docker", "network", "create"]:
            return subprocess.CompletedProcess(cmd, 0, "netid\n", "")
        if cmd[:2] == ["docker", "run"] and "otel/opentelemetry-collector-contrib:0.98.0" in cmd:
            # Write exported OTLP trace line into the mounted /otel-out directory
            vol = cmd[cmd.index("-v") + 1].rsplit(":", 1)[0]
            with open(os.path.join(vol, "traces.json"), "w", encoding="utf-8") as f:
                f.write(sample_otlp + "\n")
            return subprocess.CompletedProcess(cmd, 0, "otelid\n", "")
        if cmd[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, "0 false true running healthy", "")
        if cmd[:2] == ["docker", "run"] and "curlimages/curl:8.7.1" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "200\n200\n200\n", "")
        if cmd[:2] == ["docker", "stats"]:
            return subprocess.CompletedProcess(cmd, 0, "14.50% 31.20%\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(phase3.subprocess, "run", fake_run)
    res = phase3._run_docker_ephemeral_sandbox(
        str(svc_dir), "order-service", 123, repo_id=5, head_sha="deadbeef", enable_telemetry_sidecar=True
    )
    assert res["status"] == "ok"
    assert res["evidence_source"] == "instrumented_runtime"
    assert res["prometheus"]["cpu_spike_pct"] == 14.5
    assert res["prometheus"]["mem_spike_pct"] == 31.2
    assert res["prometheus"]["total_requests"] == 3
    assert len(res["resourceSpans"]) == 1
    assert res["route_coverage"]["tested"] == 3

    # Verify --internal network creation and full teardown
    assert any(c[:4] == ["docker", "network", "create", "--driver"] and "--internal" in c for c in commands)
    assert any(c[:3] == ["docker", "network", "rm"] for c in commands)
    assert any(c[:3] == ["docker", "rm", "-f"] for c in commands)
    assert any(c[:3] == ["docker", "rmi", "-f"] for c in commands)


def test_canary_runner_prometheus_and_trace_queries(monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "phase3_sandbox"))
    import run_canary_gate as rcg

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code
        def raise_for_status(self):
            pass
        def json(self):
            return self._payload

    def fake_get(url, params=None, timeout=10):
        if "/api/v1/query" in url:
            q = (params or {}).get("query", "")
            if "container_cpu_usage_seconds_total" in q:
                return FakeResp({"status": "success", "data": {"result": [{"value": [0, "22.5"]}]}})
            if "container_memory_working_set_bytes" in q:
                return FakeResp({"status": "success", "data": {"result": [{"value": [0, "41.0"]}]}})
            if "restarts_total" in q:
                return FakeResp({"status": "success", "data": {"result": [{"value": [0, "1"]}]}})
            if 'status=~"5.."' in q:
                return FakeResp({"status": "success", "data": {"result": [{"value": [0, "2"]}]}})
            if "http_requests_total" in q:
                return FakeResp({"status": "success", "data": {"result": [{"value": [0, "100"]}]}})
        if "/api/traces" in url:
            return FakeResp({
                "data": [{
                    "traceID": "tr-live",
                    "processes": {"p1": {"serviceName": "order-service"}},
                    "spans": [{"spanID": "s1", "processID": "p1", "operationName": "GET /orders", "duration": 15000, "tags": []}],
                }]
            })
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(rcg.requests, "get", fake_get)
    live = rcg.run_live_canary_probe(
        probe_url=None,
        prometheus_url="http://prometheus:9090",
        trace_url="http://jaeger:16686",
        service_name="order-service",
    )
    assert live["evidence_mode"] == "live_observability"
    assert live["prometheus"]["cpu_spike_pct"] == 22.5
    assert live["prometheus"]["pod_restarts"] == 1
    assert live["prometheus"]["http_5xx_count"] == 2.0
    assert len(live["spans"]) == 1
    assert live["spans"][0]["service"] == "order-service"


def test_fail_closed_github_check_for_high_risk_incomplete_exception_and_multiservice(monkeypatch):
    import datetime
    repo = db.add_repo("org/fail-closed-gh", installation_id=88)

    def _base_mocks():
        monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {
            "confirmed_services": ["svc-a", "svc-b"], "discovery_status": "complete",
            "uncertain_directories": [], "limitations": [],
        })
        monkeypatch.setattr(pipeline, "collect_repo_history", lambda **kw: {
            "discovery": {"confirmed_services": ["svc-a", "svc-b"], "discovery_status": "complete", "uncertain_directories": [], "limitations": []},
            "confirmed_set": {"svc-a", "svc-b"}, "service_commits": {"svc-a": {"c1"}, "svc-b": {"c2"}},
            "commit_touched_services": {"c1": ["svc-a"], "c2": ["svc-b"]}, "all_pairwise": [],
            "window_start": datetime.datetime.now(datetime.timezone.utc),
            "window_end": datetime.datetime.now(datetime.timezone.utc),
            "days": 30, "commits_examined": 2, "commits_processed": 2,
            "duplicate_commits_removed": 0, "invalid_timestamp_commits": 0, "root_only_commits": 0,
            "history_status": "complete", "history_complete": True, "errors": [], "limitations": [],
        })

    _base_mocks()
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: 101)
    monkeypatch.setattr(pipeline, "post_pr_comment", lambda *a, **kw: None)

    # 1. Multi-service: LOW_RISK (svc-a) + INCOMPLETE (svc-b due to deleted Phase 2 spec) -> failure
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["svc-a", "svc-b"])
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda inst, fn, svc, *a, **kw: (
        {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "spec_status": "no_breaking_changes", "spec_deleted": False}
        if svc == "svc-a"
        else {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "spec_status": "missing", "spec_deleted": True}
    ))
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
        "evidence_complete": True,
        "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    recorded = []
    monkeypatch.setattr(pipeline, "complete_check", lambda inst, fn, cid, conc, title, summary: recorded.append((cid, conc, title, summary)))
    pipeline.run_pipeline(repo, 201, "sha201", "main")
    assert recorded[-1][1] == "neutral"
    assert live_logs.get_live_logs("phase1")["result"]["service"] == "svc-b"

    # 2. Multi-service: INCOMPLETE (svc-a) + HIGH_RISK (svc-b) -> HIGH_RISK takes priority -> failure
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda inst, fn, svc, *a, **kw: (
        {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "spec_status": "invalid", "spec_deleted": False}
        if svc == "svc-a"
        else {"api_changes": 2, "downstream_count": 1, "blast_radius": 2, "downstream_services": ["gw"], "breaking_messages": ["removed"], "spec_status": "breaking_changes_found", "spec_deleted": False}
    ))
    pipeline.run_pipeline(repo, 202, "sha202", "main")
    assert recorded[-1][1] == "failure"
    assert live_logs.get_live_logs("phase1")["result"]["service"] == "svc-b"
    assert live_logs.get_live_logs("phase1")["result"]["decision"] == "HIGH_RISK"

    # 3. Unhandled engine exception -> failure with sanitized summary (no secrets/paths/internal URLs)
    monkeypatch.setattr(
        pipeline,
        "get_pr_services",
        lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("Bearer secret_jwt_12345 failed at E:\\Research\\secret\\app.py via http://127.0.0.1:8000/v1")
        ),
    )
    pipeline.run_pipeline(repo, 203, "sha203", "main")
    cid, conc, title, summary = recorded[-1]
    assert cid == 101
    assert conc == "failure"
    assert "Error" in title
    assert "secret_jwt_12345" not in summary
    assert "E:\\Research" not in summary
    assert "127.0.0.1:8000" not in summary
    assert live_logs.get_live_logs("phase1")["engineStatus"] == "failed"
    assert live_logs.get_live_logs("phase1")["githubReportingStatus"] == "reported"


def test_create_check_reconciliation_prevents_duplicates_and_aborts_on_reconcile_error(monkeypatch):
    import requests
    from app.github import checks

    monkeypatch.setattr(pipeline.time, "sleep", lambda _: None)

    # 1. find_existing_check ignores stale 'completed' runs and picks active 'in_progress' run
    class FakeCheckResp:
        def __init__(self, runs):
            self._runs = runs
        def raise_for_status(self):
            pass
        def json(self):
            return {"check_runs": self._runs}

    monkeypatch.setattr(checks, "_headers", lambda inst: {"Authorization": "token t"})
    monkeypatch.setattr(
        checks.requests,
        "get",
        lambda *a, **kw: FakeCheckResp([
            {"id": 10, "name": "C-Score", "head_sha": "abc1234", "status": "completed"},
            {"id": 11, "name": "Other-Check", "head_sha": "abc1234", "status": "in_progress"},
            {"id": 12, "name": "C-Score", "head_sha": "wrongsha", "status": "in_progress"},
            {"id": 13, "name": "C-Score", "head_sha": "abc1234", "status": "in_progress"},
        ]),
    )
    assert checks.find_existing_check(1, "org/repo", "abc1234") == 13

    # 2. Ambiguous ConnectionError on create_check -> reconciles active check_id=456 without duplicate POST
    post_calls = []
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: (post_calls.append(1) or (_ for _ in ()).throw(requests.ConnectionError("response lost"))))
    monkeypatch.setattr(pipeline, "find_existing_check", lambda *a, **kw: 456)
    cid, err = pipeline._safe_create_check(1, "org/repo", "abc1234")
    assert cid == 456
    assert err is None
    assert len(post_calls) == 1  # Never issued a duplicate POST!

    # 3. Ambiguous failure + find_existing_check fails -> MUST NOT blindly retry POST
    post_calls2 = []
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: (post_calls2.append(1) or (_ for _ in ()).throw(requests.Timeout("timeout"))))
    monkeypatch.setattr(pipeline, "find_existing_check", lambda *a, **kw: (_ for _ in ()).throw(requests.ConnectionError("reconcile down")))
    cid2, err2 = pipeline._safe_create_check(1, "org/repo", "abc1234")
    assert cid2 is None
    assert "Reconciliation failed" in err2
    assert len(post_calls2) == 1


def test_orphaned_in_progress_check_and_rate_limit_classification(monkeypatch):
    import requests
    monkeypatch.setattr(pipeline.time, "sleep", lambda _: None)

    def _http_err(status_code: int, headers: dict):
        resp = requests.Response()
        resp.status_code = status_code
        resp.headers.update(headers)
        return requests.HTTPError(f"{status_code} error", response=resp)

    # 429 with bounded Retry-After -> retries
    should, ambig, wait = pipeline._classify_http_retry(_http_err(429, {"Retry-After": "2"}), 0)
    assert should is True and ambig is False and wait == 2.0

    # 429 with excessive Retry-After (>10s) -> fails safely without waiting
    should_big, _, _ = pipeline._classify_http_retry(_http_err(429, {"Retry-After": "120"}), 0)
    assert should_big is False

    # 403 with X-RateLimit-Remaining: 0 -> retries
    should_rl, _, _ = pipeline._classify_http_retry(_http_err(403, {"X-RateLimit-Remaining": "0", "Retry-After": "1"}), 0)
    assert should_rl is True

    # 403 without rate-limit headers -> permanent failure (no retry)
    should_perm, _, _ = pipeline._classify_http_retry(_http_err(403, {}), 0)
    assert should_perm is False

    # Orphaned in_progress Check Run when complete_check fails after create_check succeeds
    repo = db.add_repo("org/orphan-test", installation_id=55)
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: 789)
    monkeypatch.setattr(pipeline, "complete_check", lambda *a, **kw: (_ for _ in ()).throw(_http_err(403, {})))
    monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {"confirmed_services": [], "discovery_status": "complete", "uncertain_directories": [], "limitations": []})
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: [])

    pipeline.run_pipeline(repo, 301, "sha301", "main")
    logs = live_logs.get_live_logs("phase1")
    assert logs["engineStatus"] == "succeeded"
    assert logs["githubReportingStatus"] == "in_progress_orphaned"
    assert logs["githubCheckId"] == 789
    assert any("[ALERT] Orphaned in_progress Check Run" in entry["message"] for entry in logs["logs"])
