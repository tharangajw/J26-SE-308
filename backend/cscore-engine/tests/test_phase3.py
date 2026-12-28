import os
import tempfile

os.environ["CSCORE_DB"] = os.path.join(tempfile.mkdtemp(), "test_phase3.db")

from app.api.telemetry import (  # noqa: E402
    TelemetryIngestRequest,
    get_phase3_dashboard,
    ingest_telemetry,
)
from app.core import db  # noqa: E402
from app.phases.phase3 import map_telemetry_to_phase3_features  # noqa: E402

db.init_db()


def test_otel_parent_child_depth_and_otlp_mapping():
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "order-service"}}
                    ]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "t1",
                                "spanId": "s1",
                                "parentSpanId": "",
                                "name": "POST /orders",
                                "kind": "SPAN_KIND_SERVER",
                                "startTimeUnixNano": 1000000000,
                                "endTimeUnixNano": 1200000000,
                                "attributes": [],
                            },
                            {
                                "traceId": "t1",
                                "spanId": "s2",
                                "parentSpanId": "s1",
                                "name": "GET /inventory",
                                "kind": "SPAN_KIND_CLIENT",
                                "startTimeUnixNano": 1010000000,
                                "endTimeUnixNano": 1100000000,
                                "attributes": [{"key": "http.method", "value": {"stringValue": "GET"}}],
                            },
                            {
                                "traceId": "t1",
                                "spanId": "s3",
                                "parentSpanId": "s2",
                                "name": "GET /pricing",
                                "kind": "SPAN_KIND_CLIENT",
                                "startTimeUnixNano": 1020000000,
                                "endTimeUnixNano": 1080000000,
                                "attributes": [{"key": "http.method", "value": {"stringValue": "GET"}}],
                            },
                        ]
                    }
                ],
            }
        ],
        "prometheus": {
            "cpu_spike_pct": 55.0,
            "mem_spike_pct": 60.0,
            "http_4xx_count": 1,
            "http_5xx_count": 4,
            "total_requests": 100,
            "pod_restarts": 1,
        },
    }

    mapped = map_telemetry_to_phase3_features(payload)
    f = mapped["features"]
    assert f["max_call_depth"] == 3
    assert f["sync_call_count"] == 2
    assert f["cpu_spike_pct"] == 55.0
    assert f["mem_spike_pct"] == 60.0
    assert f["error_rate_pct"] == 4.0
    assert mapped["prometheus_metrics"]["client_4xx_rate_pct"] == 1.0
    assert f["pod_restarts"] == 1


def test_telemetry_ingestion_and_289_gate():
    # 1. Healthy canary -> PROCEED
    h_data = ingest_telemetry(
        TelemetryIngestRequest(
            service_name="user-service",
            pr_number=101,
            sandbox_id="kind-pr-101",
            phase1={"commit_freq": 2.0, "co_deploy_rate": 0.0},
            phase2={"api_changes": 0, "downstream_count": 0},
            spans=[
                {"traceId": "tr1", "spanId": "sp1", "parentSpanId": "", "service": "user-service", "operation": "GET /health", "durationMs": 12, "type": "INTERNAL", "status": "OK"}
            ],
            prometheus={"cpu_spike_pct": 15.0, "mem_spike_pct": 25.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        ),
        x_cscore_api_key=None,
    )
    assert h_data["gate_action"] == "PROCEED"
    assert h_data["cscore"] <= 40.5
    assert h_data["warning"] is None

    # 2. Pod crash / OOM canary -> ABORT (> 40.5%)
    c_data = ingest_telemetry(
        TelemetryIngestRequest(
            service_name="order-service",
            pr_number=102,
            sandbox_id="kind-pr-102",
            phase1={"commit_freq": 12.0, "co_deploy_rate": 0.65},
            phase2={"api_changes": 0, "downstream_count": 1},
            spans=[
                {"traceId": "tr2", "spanId": "sp1", "parentSpanId": "", "service": "gateway", "operation": "POST /orders", "durationMs": 1200, "type": "SYNC_HTTP", "status": "ERROR"},
                {"traceId": "tr2", "spanId": "sp2", "parentSpanId": "sp1", "service": "order-service", "operation": "OOMKilled", "durationMs": 1150, "type": "INTERNAL", "status": "ERROR"},
            ],
            prometheus={"cpu_spike_pct": 85.0, "mem_spike_pct": 96.0, "error_rate_pct": 10.0, "pod_restarts": 6},
        ),
        x_cscore_api_key=None,
    )
    assert c_data["gate_action"] == "ABORT"
    assert c_data["cscore"] > 40.5
    assert c_data["warning"] is not None

    # 3. Dashboard reflects live ingested data
    d_json = get_phase3_dashboard()
    assert d_json["hasCanaryData"] is True
    assert d_json["latest"]["service"] == "order-service"
    assert d_json["latest"]["decision"] == "ABORT"


def test_ephemeral_pr_sandbox_from_github_tarball(monkeypatch):
    import io
    import tarfile
    from app.phases import phase3

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        code = b"const axios = require('axios');\naxios.get('http://book-service/books');\n"
        info = tarfile.TarInfo("repo-sha123/order-service/index.js")
        info.size = len(code)
        tf.addfile(info, io.BytesIO(code))

    class FakeResp:
        content = buf.getvalue()
        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda inst_id: "fake-token")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: FakeResp())
    monkeypatch.setattr(phase3, "_run_docker_ephemeral_sandbox", lambda *a, **kw: None)

    res = phase3.run_ephemeral_pr_sandbox(
        installation_id=1,
        full_name="tharangajw/rp-core-product",
        repo_id=1,
        pr_number=205,
        head_sha="abcdef123456",
        service="order-service",
        downstream_services=["book-service"],
    )
    assert res["sandbox_id"] == "cscore-canary-pr-205"
    assert res["features"]["max_call_depth"] >= 2
    assert res["features"]["sync_call_count"] >= 1
    assert len(res["normalized_spans"]) >= 2


def test_http_500_fault_triggers_high_risk(monkeypatch):
    import io
    import tarfile
    from app.ml.scorer import predict_cscore
    from app.phases import phase3

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        code = b"app.post('/orders', (req, res) => {\n  res.status(500).json({ error: 'Downstream timeout' });\n});\n"
        info = tarfile.TarInfo("repo-sha999/order-service/index.js")
        info.size = len(code)
        tf.addfile(info, io.BytesIO(code))

    class FakeResp:
        content = buf.getvalue()
        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda inst_id: "fake-token")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: FakeResp())
    monkeypatch.setattr(phase3, "_run_docker_ephemeral_sandbox", lambda *a, **kw: None)

    res = phase3.run_ephemeral_pr_sandbox(
        installation_id=1,
        full_name="tharangajw/rp-core-product",
        repo_id=1,
        pr_number=206,
        head_sha="abcdef999",
        service="order-service",
        downstream_services=["book-service"],
    )
    assert res["features"]["error_rate_pct"] >= 25.0
    score = predict_cscore({
        "commit_freq": 0.0, "co_deploy_rate": 0.0, "api_changes": 0.0, "downstream_count": 0.0,
        **res["features"],
    })
    assert score["cscore"] > 40.5
    assert score["decision"] == "HIGH_RISK"


def test_evidence_source_docker_failures_missing_dir_and_tar_traversal(monkeypatch):
    import io
    import subprocess
    import tarfile
    from app.phases import phase3

    # 1. Missing service directory -> unavailable (never fake all-zero healthy)
    empty_buf = io.BytesIO()
    with tarfile.open(fileobj=empty_buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("repo-sha/other-service/app.py")
        info.size = 4
        tf.addfile(info, io.BytesIO(b"pass"))

    class Resp:
        def __init__(self, data):
            self.content = data
        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda _: "tok")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: Resp(empty_buf.getvalue()))
    res_missing = phase3.run_ephemeral_pr_sandbox(1, "o/r", 1, 301, "sha301", "order-service")
    assert res_missing["status"] == "unavailable"
    assert res_missing["evidence_source"] == "unavailable"
    assert res_missing["features"] is None

    # 2. Tar path traversal rejected
    evil_buf = io.BytesIO()
    with tarfile.open(fileobj=evil_buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("repo-sha/../evil.txt")
        info.size = 3
        tf.addfile(info, io.BytesIO(b"bad"))
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: Resp(evil_buf.getvalue()))
    res_evil = phase3.run_ephemeral_pr_sandbox(1, "o/r", 1, 302, "sha302", "order-service")
    assert res_evil["status"] == "execution_failed"
    assert res_evil["evidence_source"] == "execution_failed"

    # 3. Docker build failure -> execution_failed (never static fallback / LOW_RISK)
    dk_buf = io.BytesIO()
    with tarfile.open(fileobj=dk_buf, mode="w:gz") as tf:
        df = b"FROM alpine\n"
        info = tarfile.TarInfo("repo-sha/order-service/Dockerfile")
        info.size = len(df)
        tf.addfile(info, io.BytesIO(df))
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: Resp(dk_buf.getvalue()))
    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "/usr/bin/docker" if cmd == "docker" else None)
    monkeypatch.setattr(
        phase3.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "build error") if cmd[:2] == ["docker", "build"] else subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    res_dk = phase3.run_ephemeral_pr_sandbox(1, "o/r", 1, 303, "sha303", "order-service")
    assert res_dk["status"] == "execution_failed"
    assert res_dk["evidence_source"] == "execution_failed"
    assert res_dk["features"] is None


def test_telemetry_isolation_and_otlp_collector_compatibility():
    # Active repo A must NOT receive telemetry when repo is omitted
    repo_a = db.add_repo("org/repo-a")["id"]
    db.save_run(repo_a, 10, "sha10", "billing-service", {
        "features": {"commit_freq": 20.0, "co_deploy_rate": 0.9, "api_changes": 5.0, "downstream_count": 3.0},
        "blast_radius": 15.0, "cscore": 98.0, "decision": "HIGH_RISK",
    })

    # Omitted repo -> isolated local/canary-sandbox, does NOT inherit repo-a's HIGH_RISK Phase 1/2
    res_local = ingest_telemetry(
        TelemetryIngestRequest(
            service_name="billing-service",
            spans=[{"traceId": "t1", "spanId": "s1", "service": "billing-service", "kind": "SERVER", "type": "SYNC_HTTP", "status": "OK"}],
            prometheus={"cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        ),
        x_cscore_api_key=None,
    )
    assert res_local["repo_identity_verified"] is False
    assert res_local["repo_id"] != repo_a
    assert res_local["gate_action"] == "PROCEED"

    # Unavailable telemetry -> INCOMPLETE (never LOW_RISK)
    res_unavail = ingest_telemetry(
        TelemetryIngestRequest(service_name="billing-service", repo="org/repo-b"),
        x_cscore_api_key=None,
    )
    assert res_unavail["evidence_source"] == "unavailable"
    assert res_unavail["decision"] == "INCOMPLETE"
    assert res_unavail["gate_action"] == "INCOMPLETE"

    # OTel Collector OTLP payload without top-level service_name
    res_otlp = ingest_telemetry(
        TelemetryIngestRequest(
            resourceSpans=[{
                "resource": {"attributes": [
                    {"key": "service.name", "value": {"stringValue": "catalog-service"}},
                    {"key": "cscore.repo", "value": {"stringValue": "org/repo-b"}},
                ]},
                "scopeSpans": [{"spans": [
                    {"traceId": "ot1", "spanId": "sp1", "parentSpanId": "", "name": "GET /items", "kind": "SPAN_KIND_SERVER", "startTimeUnixNano": 1000000, "endTimeUnixNano": 2000000, "attributes": []},
                ]}],
            }]
        ),
        x_cscore_api_key=None,
    )
    assert res_otlp["service_name"] == "catalog-service"
    assert res_otlp["evidence_source"] == "distributed_trace"


def test_otel_dedup_missing_parent_inbound_outbound_4xx_5xx_and_prometheus_deltas():
    from app.phases.phase3 import aggregate_prometheus_metrics

    # OTel: duplicate span, missing parent, inbound SERVER vs outbound CLIENT, 4xx vs 5xx, request error rate
    mapped = map_telemetry_to_phase3_features({
        "spans": [
            {"traceId": "tr1", "spanId": "s1", "parentSpanId": "", "service": "gw", "kind": "SERVER", "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr1", "spanId": "s1", "parentSpanId": "", "service": "gw", "kind": "SERVER", "type": "SYNC_HTTP", "status": "OK"},  # dup
            {"traceId": "tr1", "spanId": "s2", "parentSpanId": "s1", "service": "db", "kind": "CLIENT", "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr1", "spanId": "s3", "parentSpanId": "s1", "service": "cache", "kind": "CLIENT", "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr2", "spanId": "s4", "parentSpanId": "missing-p", "service": "svc", "kind": "SERVER", "type": "SYNC_HTTP", "status": "CLIENT_ERROR", "httpStatusCode": 404},
        ],
        "prometheus": {
            "cpu_spike_pct": 0.0,
            "mem_spike_pct": 20.0,
            "total_requests": 100,
            "http_4xx_count": 10,
            "http_5xx_count": 1,
            "pod_restarts_start": 5,
            "pod_restarts_end": 2,  # counter reset!
        },
    })
    tm = mapped["trace_metadata"]
    assert tm["duplicate_spans_removed"] == 1
    assert tm["missing_parent_spans"] == 1
    assert tm["trace_complete"] is False
    assert mapped["features"]["sync_call_count"] == 2  # only outbound CLIENT spans in tr1, not SERVER s1/s4
    assert tm["request_error_rate_pct"] == 0.0  # CLIENT errors are outbound diagnostics, not inbound SERVER failures
    assert tm["outbound_error_count"] == 2

    pm = mapped["prometheus_metrics"]
    assert pm["error_rate_pct"] == 1.0  # 5xx only, not 4xx
    assert pm["client_4xx_rate_pct"] == 10.0
    assert pm["pod_restarts"] == 2
    assert pm["counter_reset_detected"] is True

    # Prometheus missing & error states
    assert aggregate_prometheus_metrics({})["prometheus_status"] == "unavailable"
    assert aggregate_prometheus_metrics({"query_error": "timeout"})["prometheus_status"] == "error"


def test_pipeline_phase3_skipped_and_unavailable_never_low_risk(monkeypatch):
    from app.services import pipeline

    repo = db.add_repo("org/pipe-test")
    # Seed stale telemetry that must NOT be reused
    db.add_telemetry(repo["id"], "order-service", "pod_restarts", 9.0)

    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})

    # 1. Phase 2 blast_radius > 0 -> Phase 3 STILL runs (not skipped), stale telemetry NOT reused, guardrail -> HIGH_RISK
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {"api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["api-gw"], "breaking_messages": ["removed"]})
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
        "evidence_complete": True, "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    res_p2_brk, _, _ = pipeline.analyze_service(repo, "org/pipe-test", 1, 50, "order-service", "main", "sha50")
    assert res_p2_brk["phase3_status"] == "ok"
    assert res_p2_brk["phase3_evidence_source"] == "instrumented_runtime"
    assert res_p2_brk["features"]["pod_restarts"] == 0
    assert res_p2_brk["decision"] == "HIGH_RISK"
    assert "phase2_blast_radius_guardrail" in res_p2_brk["governance_overrides"]

    # 2. Phase 2 blast_radius == 0 + Phase 3 unavailable -> INCOMPLETE (never LOW_RISK)
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []})
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "unavailable", "evidence_source": "unavailable",
        "evidence_complete": False, "features": None, "normalized_spans": [], "prometheus_metrics": {},
    })
    res_inc, _, _ = pipeline.analyze_service(repo, "org/pipe-test", 1, 51, "order-service", "main", "sha51")
    assert res_inc["decision"] == "INCOMPLETE"

    # 3. Phase 2 blast_radius == 0 + Phase 3 execution_failed -> HIGH_RISK (never LOW_RISK)
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "execution_failed", "evidence_source": "execution_failed",
        "evidence_complete": False, "features": None, "normalized_spans": [], "prometheus_metrics": {}, "error": "build failed",
    })
    res_fail, _, _ = pipeline.analyze_service(repo, "org/pipe-test", 1, 52, "order-service", "main", "sha52")
    assert res_fail["decision"] == "HIGH_RISK"


def test_docker_network_none_security_flags_and_readiness_polling(monkeypatch, tmp_path):
    import subprocess
    import pytest
    from app.phases import phase3

    svc_dir = tmp_path / "order-service"
    svc_dir.mkdir()
    (svc_dir / "Dockerfile").write_text("FROM alpine\n", encoding="utf-8")

    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "/usr/bin/docker" if cmd == "docker" else None)
    monkeypatch.setattr(phase3.time, "sleep", lambda _: None)

    # 1. Multi-step readiness polling: starting -> starting -> healthy; verify security & network flags
    captured_run_cmd = []
    inspect_outputs = iter([
        "0 false true running starting",
        "0 false true running starting",
        "0 false true running healthy",
    ])

    def fake_run_ok(cmd, **kw):
        if cmd[:2] == ["docker", "run"]:
            captured_run_cmd.extend(cmd)
            return subprocess.CompletedProcess(cmd, 0, "cid\n", "")
        if cmd[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, next(inspect_outputs), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(phase3.subprocess, "run", fake_run_ok)
    res_ok = phase3._run_docker_ephemeral_sandbox(str(svc_dir), "order-service", 77, repo_id=9, head_sha="abc12345")
    assert res_ok["status"] == "ok"
    assert "--network" in captured_run_cmd and captured_run_cmd[captured_run_cmd.index("--network") + 1] == "none"
    assert "-P" not in captured_run_cmd and "-p" not in captured_run_cmd
    assert "--user" in captured_run_cmd and "65534:65534" in captured_run_cmd
    assert "--cpus" in captured_run_cmd and "0.5" in captured_run_cmd
    assert "--memory" in captured_run_cmd and "256m" in captured_run_cmd
    assert "--pids-limit" in captured_run_cmd and "64" in captured_run_cmd
    assert "--cap-drop" in captured_run_cmd and "ALL" in captured_run_cmd
    assert "--security-opt" in captured_run_cmd and "no-new-privileges:true" in captured_run_cmd
    with pytest.raises(StopIteration):
        next(inspect_outputs)

    # 2. Container OOMKilled -> immediate execution_failed
    monkeypatch.setattr(
        phase3.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "1 true false exited none", "")
        if cmd[:2] == ["docker", "inspect"]
        else subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    res_oom = phase3._run_docker_ephemeral_sandbox(str(svc_dir), "order-service", 78, repo_id=9, head_sha="abc12345")
    assert res_oom["status"] == "execution_failed"
    assert "OOMKilled" in res_oom["error"]

    # 3. Startup timeout while still 'starting' -> execution_failed (never LOW_RISK)
    clock = iter([0.0, 0.4, 0.9, 1.5])
    monkeypatch.setattr(phase3.time, "monotonic", lambda: next(clock, 2.0))
    monkeypatch.setattr(
        phase3.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "0 false true running starting", "")
        if cmd[:2] == ["docker", "inspect"]
        else subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    res_to = phase3._run_docker_ephemeral_sandbox(
        str(svc_dir), "order-service", 79, repo_id=9, head_sha="abc12345", startup_timeout_s=1.0
    )
    assert res_to["status"] == "execution_failed"
    assert "timed out" in res_to["error"]


def test_docker_health_only_classification_and_restart_semantics(monkeypatch, tmp_path):
    import io
    import subprocess
    import tarfile
    from app.phases import phase3

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        df = b"FROM alpine\n"
        info = tarfile.TarInfo("repo-sha/order-service/Dockerfile")
        info.size = len(df)
        tf.addfile(info, io.BytesIO(df))

    class Resp:
        content = buf.getvalue()
        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda _: "tok")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: Resp())
    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "/usr/bin/docker" if cmd == "docker" else None)
    monkeypatch.setattr(phase3.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        phase3.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "2 false true running healthy", "")
        if cmd[:2] == ["docker", "inspect"]
        else subprocess.CompletedProcess(cmd, 0, "", ""),
    )

    res = phase3.run_ephemeral_pr_sandbox(1, "o/r", 1, 88, "sha88", "order-service")
    assert res["evidence_source"] == "container_health_only"
    assert res["evidence_complete"] is False
    assert res["normalized_spans"] == []  # no synthetic span
    assert res["docker_container_restart_count"] == 2
    assert "pod_restarts" in res["missing_features"]
    assert "error_rate_pct" in res["missing_features"]
    assert "cpu_spike_pct" in res["prometheus_metrics"]["missing_metrics"]
    assert "mem_spike_pct" in res["prometheus_metrics"]["missing_metrics"]
    assert res["route_coverage"]["tested"] == 0


def test_pipeline_scoring_gate_blocks_incomplete_and_static_evidence(monkeypatch):
    from app.services import pipeline

    repo = db.add_repo("org/gate-test")
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []})

    scorer_calls = []
    real_predict = pipeline.predict_cscore

    def spy_predict(feats):
        scorer_calls.append(feats)
        return real_predict(feats)

    monkeypatch.setattr(pipeline, "predict_cscore", spy_predict)

    # 1. container_health_only (evidence_complete=False) -> INCOMPLETE, scorer NOT called
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "container_health_only",
        "evidence_complete": False, "features": {"max_call_depth": 0, "sync_call_count": 0, "cpu_spike_pct": 0.0, "mem_spike_pct": 0.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    res_health, _, _ = pipeline.analyze_service(repo, "org/gate-test", 1, 90, "order-service", "main", "sha90")
    assert res_health["decision"] == "INCOMPLETE"
    assert res_health["cscore"] is None
    assert len(scorer_calls) == 0

    # 2. static_estimation (evidence_complete=False) -> INCOMPLETE, scorer NOT called
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "static_estimation",
        "evidence_complete": False, "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 18.0, "mem_spike_pct": 30.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    res_static, _, _ = pipeline.analyze_service(repo, "org/gate-test", 1, 91, "order-service", "main", "sha91")
    assert res_static["decision"] == "INCOMPLETE"
    assert len(scorer_calls) == 0

    # 3. Missing/invalid evidence_complete ("yes") -> fails closed to INCOMPLETE
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
        "evidence_complete": "yes", "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    res_inv, _, _ = pipeline.analyze_service(repo, "org/gate-test", 1, 92, "order-service", "main", "sha92")
    assert res_inv["decision"] == "INCOMPLETE"
    assert len(scorer_calls) == 0

    # 4. Complete valid evidence -> scorer IS called
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime",
        "evidence_complete": True, "features": {"max_call_depth": 2, "sync_call_count": 1, "cpu_spike_pct": 15.0, "mem_spike_pct": 25.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    res_ok, _, _ = pipeline.analyze_service(repo, "org/gate-test", 1, 93, "order-service", "main", "sha93")
    assert res_ok["decision"] == "LOW_RISK"
    assert len(scorer_calls) == 1

    # 5. GitHub Check completes as 'failure' (fail-closed) on INCOMPLETE
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "container_health_only",
        "evidence_complete": False, "features": {"max_call_depth": 0, "sync_call_count": 0, "cpu_spike_pct": 0.0, "mem_spike_pct": 0.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["order-service"])
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: 123)
    conclusions = []
    monkeypatch.setattr(pipeline, "complete_check", lambda inst, fn, cid, conc, title, summary: conclusions.append((conc, title)))
    pipeline.run_pipeline(repo, 94, "sha94", "main")
    assert conclusions[0][0] == "failure"
    assert "Incomplete" in conclusions[0][1]


def test_telemetry_api_rejects_partial_evidence_from_proceed(monkeypatch):
    from app.api import telemetry as tel_mod

    scorer_calls = []
    real_predict = tel_mod.predict_cscore

    def spy_predict(feats):
        scorer_calls.append(feats)
        return real_predict(feats)

    monkeypatch.setattr(tel_mod, "predict_cscore", spy_predict)

    # 1. Partial Prometheus (missing pod_restarts & cpu_spike_pct) -> INCOMPLETE, scorer NOT called
    res_partial = ingest_telemetry(
        TelemetryIngestRequest(
            service_name="pay-service",
            repo="org/partial-test",
            spans=[{"traceId": "t1", "spanId": "s1", "service": "pay-service", "kind": "SERVER", "status": "OK"}],
            prometheus={"mem_spike_pct": 25.0, "error_rate_pct": 0.0},
        ),
        x_cscore_api_key=None,
    )
    assert res_partial["decision"] == "INCOMPLETE"
    assert res_partial["gate_action"] == "INCOMPLETE"
    assert res_partial["cscore"] is None
    assert len(scorer_calls) == 0

    # 2. Trace-only without Prometheus metrics -> INCOMPLETE, scorer NOT called
    res_trace_only = ingest_telemetry(
        TelemetryIngestRequest(
            service_name="pay-service",
            repo="org/partial-test",
            spans=[{"traceId": "t2", "spanId": "s1", "service": "pay-service", "kind": "SERVER", "status": "OK"}],
        ),
        x_cscore_api_key=None,
    )
    assert res_trace_only["decision"] == "INCOMPLETE"
    assert res_trace_only["gate_action"] == "INCOMPLETE"
    assert len(scorer_calls) == 0


def test_fetch_pr_service_snapshot_rejects_symlink_and_traversal(monkeypatch, tmp_path):
    import io
    import tarfile
    import pytest
    from app.phases import phase3

    def _add_file(tf, name: str, data: bytes):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    class FakeResp:
        def __init__(self, data: bytes):
            self.content = data

        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda _: "tok")

    # Symlink member must be rejected
    sym_buf = io.BytesIO()
    with tarfile.open(fileobj=sym_buf, mode="w:gz") as tf:
        sym = tarfile.TarInfo("repo-sha/my-service/evil-link")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: FakeResp(sym_buf.getvalue()))
    with pytest.raises(ValueError, match="Unsafe tar archive member"):
        phase3._fetch_pr_service_snapshot(1, "o/r", "sha2", "my-service", str(tmp_path / "snap2"))

    # Path traversal must be rejected
    trav_buf = io.BytesIO()
    with tarfile.open(fileobj=trav_buf, mode="w:gz") as tf:
        _add_file(tf, "repo-sha/../outside.txt", b"bad")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: FakeResp(trav_buf.getvalue()))
    with pytest.raises(ValueError, match="Unsafe tar archive member"):
        phase3._fetch_pr_service_snapshot(1, "o/r", "sha3", "my-service", str(tmp_path / "snap3"))


def test_extract_routes_js_ts_py(tmp_path):
    from app.phases import phase3

    svc_poly = tmp_path / "poly"
    svc_poly.mkdir()
    (svc_poly / "app.js").write_text("app.get('/orders', fn); router.post('/items', fn);", encoding="utf-8")
    (svc_poly / "api.ts").write_text("router.delete('/orders/:id', fn);", encoding="utf-8")
    (svc_poly / "main.py").write_text("@app.put('/users')\n@bp.route('/legacy', methods=['GET', 'POST'])\n", encoding="utf-8")
    poly_routes = phase3._extract_routes(str(svc_poly))
    assert ("GET", "/orders") in poly_routes
    assert ("POST", "/items") in poly_routes
    assert ("DELETE", "/orders/:id") in poly_routes
    assert ("PUT", "/users") in poly_routes
    assert ("GET", "/legacy") in poly_routes
    assert ("POST", "/legacy") in poly_routes


def test_unsupported_project_without_dockerfile_returns_incomplete(monkeypatch, tmp_path):
    import io
    import tarfile
    from app.phases import phase3

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in [
            ("repo-sha/pom.xml", b"<project/>"),
            ("repo-sha/unsupported-svc/pom.xml", b"<project/>"),
        ]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))

    class Resp:
        content = buf.getvalue()

        def raise_for_status(self):
            pass

    monkeypatch.setattr(phase3, "get_installation_token", lambda _: "tok")
    monkeypatch.setattr(phase3.requests, "get", lambda *a, **kw: Resp())
    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "/usr/bin/docker" if cmd == "docker" else None)

    res = phase3.run_ephemeral_pr_sandbox(1, "o/r", 20, 18, "sha18", "unsupported-svc")
    assert res["status"] == "ok"
    assert res["evidence_source"] == "static_estimation"
    assert res["evidence_complete"] is False


def test_missing_cpu_memory_alone_does_not_mark_phase3_incomplete():
    from app.phases.phase3 import map_telemetry_to_phase3_features

    # D: CPU and memory missing, all other required Phase 3 evidence present -> complete
    res_complete = map_telemetry_to_phase3_features({
        "spans": [
            {"traceId": "t1", "spanId": "s1", "name": "GET /health", "kind": "SERVER", "startTimeUnixNano": 1000, "endTimeUnixNano": 2000},
        ],
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0},
    })
    assert res_complete["evidence_complete"] is True
    assert res_complete["missing_features"] == []
    assert "cpu_spike_pct" in res_complete["prometheus_metrics"]["missing_metrics"]
    assert "mem_spike_pct" in res_complete["prometheus_metrics"]["missing_metrics"]

    # E: Unrelated required feature missing (pod_restarts) -> INCOMPLETE
    res_incomplete = map_telemetry_to_phase3_features({
        "spans": [
            {"traceId": "t1", "spanId": "s1", "name": "GET /health", "kind": "SERVER", "startTimeUnixNano": 1000, "endTimeUnixNano": 2000},
        ],
        "prometheus": {"cpu_spike_pct": 25.0, "mem_spike_pct": 30.0, "error_rate_pct": 0.0},
    })
    assert res_incomplete["evidence_complete"] is False
    assert "pod_restarts" in res_incomplete["missing_features"]
