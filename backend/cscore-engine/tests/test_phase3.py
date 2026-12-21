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
    assert f["error_rate_pct"] == 5.0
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
    assert h_data["cscore"] <= 28.9
    assert h_data["warning"] is None

    # 2. Pod crash / OOM canary -> ABORT (> 28.9%)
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
    assert c_data["cscore"] > 28.9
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
    score = predict_cscore(res["features"])
    assert score["cscore"] > 28.9
    assert score["decision"] == "HIGH_RISK"
