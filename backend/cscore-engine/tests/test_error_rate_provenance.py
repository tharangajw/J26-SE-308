"""Regression tests for PR #22 error-rate provenance, fail-closed completeness, OTel status, and GitHub Check reporting."""
import json
from unittest.mock import patch

from app.core import db
from app.core.config import FEATURE_NAMES, MODEL_FEATURES, THRESHOLD
from app.github.checks import build_report
from app.ml.scorer import predict_cscore
from app.phases.phase3 import (
    aggregate_otel_traces,
    aggregate_prometheus_metrics,
    map_telemetry_to_phase3_features,
    run_ephemeral_pr_sandbox,
)
from app.phases.runner_phase3 import (
    complete_runner_phase3_job,
    map_runner_evidence_to_phase3,
    validate_runner_evidence,
)
from app.services import pipeline


def _make_runner_evidence(job_id="p3-20-22-test", service_name="spring-petclinic-visits-service", **overrides):
    ev = {
        "schema_version": "1.0",
        "job_id": job_id,
        "external_repo": "tharangajw/spring-petclinic-microservices",
        "pr_number": 22,
        "expected_sha": "c" * 40,
        "actual_sha": "c" * 40,
        "sha_verified": True,
        "workflow_run_id": 52104708437,
        "service_name": service_name,
        "technology": "java-maven",
        "adapter_version": "2.0.0",
        "build_strategy": "paketo_buildpacks",
        "execution_environment": "ephemeral_kind_kubernetes",
        "build_status": "succeeded",
        "runtime_status": "running",
        "telemetry": {
            "resourceSpans": [],
            "spans": [],
            "http_probes": {
                "tested": 3,
                "http_5xx_count": 0,
                "http_4xx_count": 2,
                "connection_failures": 0,
                "probe_error_rate_pct": 0.0,
                "scope": "probe_derived",
            },
            "cpu_spike_pct": 99.69,
            "mem_spike_pct": 35.47,
            "sampling_method": "k8s_metrics_api_time_series_max",
        },
        "kubernetes_available": True,
        "pod_restarts": 0,
        "pod_restarts_source": "kubernetes_api",
        "pod_restarts_collected_at": "2026-12-27T11:59:38+00:00",
        "field_completeness": {
            "otel_spans": True,
            "cpu_spike_pct": True,
            "mem_spike_pct": True,
            "error_rate_pct": True,
            "pod_restarts": True,
        },
        "missing_evidence_reasons": [],
        "timestamps": {"started_at": "2026-12-27T11:58:00+00:00", "completed_at": "2026-12-27T12:00:00+00:00"},
    }
    ev.update(overrides)
    return ev


def _otlp_span(trace_id, span_id, name, kind="SPAN_KIND_SERVER", parent_id="", status_code=0, attrs=None):
    return {
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": parent_id,
        "name": name,
        "kind": kind,
        "startTimeUnixNano": 1_000_000,
        "endTimeUnixNano": 5_000_000,
        "status": {"code": status_code} if status_code else {},
        "attributes": attrs or [],
    }


def _wrap_otlp(service_name, spans):
    return [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service_name}}]},
        "scopeSpans": [{"spans": spans}],
    }]


def test_pr22_outbound_client_errors_do_not_produce_909_error_rate():
    """Req 1 & 2: 2 failed outbound CLIENT spans out of 22 traces must not produce 9.09% error_rate_pct, and remain diagnostic."""
    spans = []
    for i in range(11):
        spans.append(_otlp_span(f"db-{i}", f"s-db-{i}", "CALL db.DATABASE_VERSION", kind="SPAN_KIND_CLIENT"))
    for i in range(7):
        spans.append(_otlp_span(f"hc-{i}", f"s-hc-{i}", "GET /actuator/health", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]))
    for i in range(2):
        spans.append(_otlp_span(f"nf-{i}", f"s-nf-{i}", "GET /**", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 404}}]))
    # The 2 failed outbound CLIENT POST spans from PR #22
    spans.append(_otlp_span("err-1", "s-err-1", "POST", kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"))
    spans.append(_otlp_span("err-2", "s-err-2", "POST", kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"))

    ev = _make_runner_evidence()
    ev["telemetry"]["resourceSpans"] = _wrap_otlp("spring-petclinic-visits-service", spans)

    mapped = map_runner_evidence_to_phase3(ev)
    assert mapped["features"]["error_rate_pct"] == 0.0
    assert mapped["error_rate_source"] == "probe_derived"
    assert mapped["error_rate_complete"] is True
    assert mapped["evidence_complete"] is True
    assert mapped["trace_metadata"]["outbound_error_count"] == 2
    assert len(mapped["trace_metadata"]["excluded_error_spans"]) == 2
    assert all(s["category"] == "outbound_client" for s in mapped["trace_metadata"]["excluded_error_spans"])
    assert any(s["status"] == "ERROR" and s["kind"] == "CLIENT" for s in mapped["normalized_spans"])

    # Verify scorer produces LOW_RISK (not 37.7 HIGH_RISK)
    res = predict_cscore({
        "commit_freq": 22.0,
        "co_deploy_rate": 0.4091,
        "api_changes": 0.0,
        "downstream_count": 0.0,
        **mapped["features"],
    })
    assert res["decision"] == "LOW_RISK"
    assert res["cscore"] < THRESHOLD


def test_startup_db_and_exporter_and_health_errors_excluded():
    """Req 3 & 4: Startup/DB init errors, health-check errors, and telemetry exporter errors are excluded from trace_error_rate_pct."""
    otlp = _wrap_otlp("svc", [
        _otlp_span("t-db", "s-db", "CREATE table visits", kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR", attrs=[{"key": "db.system", "value": {"stringValue": "h2"}}]),
        _otlp_span("t-exp", "s-exp", "POST http://otel-collector:4318/v1/traces", kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"),
        _otlp_span("t-zip", "s-zip", "POST http://zipkin:9411/api/v2/spans", kind="SPAN_KIND_INTERNAL", status_code="STATUS_CODE_ERROR"),
        _otlp_span("t-hc", "s-hc", "GET /actuator/health", kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"),
    ])
    mapped = map_telemetry_to_phase3_features({"resourceSpans": otlp, "prometheus": {"cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "pod_restarts": 0}})
    assert mapped["trace_metadata"]["request_error_rate_pct"] is None
    assert mapped["features"]["error_rate_pct"] is None
    assert mapped["error_rate_complete"] is False
    assert "error_rate_pct" in mapped["missing_features"]
    assert mapped["evidence_complete"] is False
    cats = {e["category"] for e in mapped["trace_metadata"]["excluded_error_spans"]}
    assert "startup_db_init" in cats or "outbound_client" in cats
    assert "telemetry_exporter" in cats
    assert "health_check" in cats


def test_http_404_not_server_error_and_actual_5xx_counted():
    """Req 5 & 6: HTTP 404 (both semconv and legacy attributes, even with ERROR status) is not a server error; actual 5xx is counted."""
    otlp = _wrap_otlp("svc", [
        _otlp_span("t-404-new", "s1", "GET /missing", kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR", attrs=[{"key": "http.response.status_code", "value": {"intValue": 404}}]),
        _otlp_span("t-404-old", "s2", "GET /old-missing", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.status_code", "value": {"intValue": 404}}]),
        _otlp_span("t-200", "s3", "GET /visits", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]),
        _otlp_span("t-503", "s4", "POST /visits", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 503}}]),
    ])
    # Without prometheus probes, OTel inbound SERVER traces compute 1/4 = 25.0%
    mapped_traces = map_telemetry_to_phase3_features({"resourceSpans": otlp, "prometheus": {"cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "pod_restarts": 0}})
    assert mapped_traces["features"]["error_rate_pct"] == 25.0
    assert mapped_traces["error_rate_source"] == "otel_server_traces"

    # With valid HTTP probes measuring 5xx = 1/4 = 25.0% and 4xx = 2/4 = 50.0%
    prom = aggregate_prometheus_metrics({"total_requests": 4, "http_5xx_count": 1, "http_4xx_count": 2, "pod_restarts": 0, "error_rate_origin": "probe_derived"})
    assert prom["error_rate_pct"] == 25.0
    assert prom["client_4xx_rate_pct"] == 50.0


def test_measured_zero_vs_missing_none_and_field_completeness(monkeypatch, tmp_path):
    """Req 7, 8, 9, 10: Measured 0.0 is valid/complete; missing or field_completeness.error_rate_pct=false stays None and produces INCOMPLETE."""
    # Measured 0.0 with total_requests > 0
    prom_ok = aggregate_prometheus_metrics({"total_requests": 3, "http_5xx_count": 0, "http_4xx_count": 2, "pod_restarts": 0})
    assert prom_ok["error_rate_pct"] == 0.0
    assert "error_rate_pct" not in prom_ok["missing_metrics"]

    # total_requests == 0 -> None and missing (never 0.0)
    prom_empty = aggregate_prometheus_metrics({"total_requests": 0, "http_5xx_count": 0, "http_4xx_count": 0, "pod_restarts": 0})
    assert prom_empty["error_rate_pct"] is None
    assert "error_rate_pct" in prom_empty["missing_metrics"]

    # field_completeness.error_rate_pct=False cannot be overridden even if spans/probes exist
    ev_fc_false = _make_runner_evidence()
    ev_fc_false["telemetry"]["resourceSpans"] = _wrap_otlp("visits", [
        _otlp_span("t1", "s1", "GET /visits", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]),
    ])
    ev_fc_false["field_completeness"]["error_rate_pct"] = False
    mapped_false = map_runner_evidence_to_phase3(ev_fc_false)
    assert mapped_false["features"]["error_rate_pct"] is None
    assert mapped_false["evidence_complete"] is False
    assert mapped_false["error_rate_complete"] is False
    assert "error_rate_pct" in mapped_false["missing_features"]

    # validate_runner_evidence rejects field_completeness.error_rate_pct=True when tested=0
    ev_fc_lie = _make_runner_evidence()
    ev_fc_lie["telemetry"]["http_probes"] = {"tested": 0, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": None}
    ev_fc_lie["field_completeness"]["error_rate_pct"] = True
    valid, errs = validate_runner_evidence(ev_fc_lie, {"job_id": ev_fc_lie["job_id"], "repo_full_name": ev_fc_lie["external_repo"], "pr_number": 22, "service_name": ev_fc_lie["service_name"], "head_sha": "c" * 40, "workflow_run_id": 52104708437})
    assert valid is False
    assert any("field_completeness.error_rate_pct" in e for e in errs)

    # Complete job with field_completeness.error_rate_pct=False -> INCOMPLETE, cscore=None
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "inc.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)
    db.create_runner_job(
        job_id="p3-inc-1", repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
        installation_id=1, pr_number=22, head_sha="c" * 40, service_name="spring-petclinic-visits-service",
        check_id=555, status="dispatched",
    )
    ev_fc_false["job_id"] = "p3-inc-1"
    check_calls = []
    with patch("app.phases.runner_phase3.get_phase1_features", return_value={"commit_freq": 22.0, "co_deploy_rate": 0.4, "coupling_index": 0.6}), \
         patch("app.phases.runner_phase3.get_phase2_features", return_value={"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: check_calls.append(a)):
        out = complete_runner_phase3_job("p3-inc-1", ev_fc_false)
    assert out["decision"] == "INCOMPLETE"
    assert out["cscore"] is None
    assert out["features"]["error_rate_pct"] is None
    assert "Unavailable (Incomplete)" in check_calls[0][5]
    assert "Error Rate Source" in check_calls[0][5]
    assert "Error Rate Evidence | Incomplete" in check_calls[0][5]
    assert "ML Raw C-Score" in check_calls[0][5]
    assert "Governance Override" in check_calls[0][5]


def test_multiservice_batch_independent_completeness_and_report(monkeypatch, tmp_path):
    """Req 11 & P1: Multi-service batch preserves independent completeness and surfaces ML raw score + override + error provenance."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "batch.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)
    for jid, svc in (("j-cust", "customers-service"), ("j-vis", "visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=22, head_sha="c" * 40, service_name=svc,
            check_id=777, batch_id="batch-22", status="dispatched",
        )

    ev_cust = _make_runner_evidence(job_id="j-cust", service_name="customers-service")
    ev_cust["telemetry"]["resourceSpans"] = _wrap_otlp("customers-service", [_otlp_span("t1", "s1", "GET /actuator/health")])
    ev_cust["telemetry"]["http_probes"] = {"tested": 0, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": None}
    ev_cust["field_completeness"]["error_rate_pct"] = False

    ev_vis = _make_runner_evidence(job_id="j-vis", service_name="visits-service")
    ev_vis["telemetry"]["resourceSpans"] = _wrap_otlp("visits-service", [_otlp_span("t2", "s2", "GET /visits", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}])])
    ev_vis["telemetry"]["http_probes"] = {"tested": 3, "http_5xx_count": 0, "http_4xx_count": 2, "probe_error_rate_pct": 0.0}

    check_calls = []
    with patch("app.phases.runner_phase3.get_phase1_features", return_value={"commit_freq": 22.0, "co_deploy_rate": 0.4091, "coupling_index": 0.66}), \
         patch("app.phases.runner_phase3.get_phase2_features", return_value={"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: check_calls.append(a)), \
         patch("app.phases.runner_phase3.update_check_progress"):
        res_cust = complete_runner_phase3_job("j-cust", ev_cust)
        res_vis = complete_runner_phase3_job("j-vis", ev_vis)

    assert res_cust["decision"] == "INCOMPLETE"
    assert res_cust["evidence_complete"] is False
    assert res_vis["decision"] == "LOW_RISK"
    assert res_vis["evidence_complete"] is True
    assert res_vis["features"]["error_rate_pct"] == 0.0
    assert len(check_calls) == 1
    assert "Incomplete Risk Assessment" in check_calls[0][4]

    # Verify build_report distinguishes ML raw score, final C-Score, override, error source & completeness
    rep = build_report(
        "visits-service",
        {
            "decision": "HIGH_RISK",
            "cscore": 37.7,
            "ml_cscore": 20.71,
            "ml_decision": "LOW_RISK",
            "governance_overrides": ["phase3_slo_breach_synthesis"],
            "threshold": THRESHOLD,
            "phase3_evidence_source": "instrumented_runtime",
            "phase3_status": "running",
            "error_rate_source": "probe_derived",
            "error_rate_complete": True,
            "features": {"commit_freq": 22.0, "co_deploy_rate": 0.4091, "max_call_depth": 2, "sync_call_count": 1, "error_rate_pct": 10.0, "pod_restarts": 0},
        },
        {"coupling_index": 0.66},
        {"blast_radius": 0, "api_changes": 0, "downstream_count": 0, "downstream_services": [], "breaking_messages": []},
    )
    assert "| ML Raw C-Score | **20.71** (LOW_RISK) |" in rep
    assert "| Governance Override | `phase3_slo_breach_synthesis` |" in rep
    assert "`probe_derived`" in rep
    assert "not application-wide traffic" in rep
    assert "| Error Rate Evidence | Complete |" in rep


def test_dockerfile_phase3_compatibility_cpu_mem_and_model_contract(monkeypatch, tmp_path):
    """Req 12, 13, 14: Dockerfile Phase 3 remains compatible, CPU/Mem are reporting-only, and model/scaler/threshold contract is untouched."""
    # Req 14: Contract check
    assert THRESHOLD == 28.9
    assert MODEL_FEATURES == [
        "commit_freq", "co_deploy_rate", "coupling_index",
        "api_changes", "downstream_count", "blast_radius",
        "max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts",
    ]
    assert FEATURE_NAMES == [
        "commit_freq", "co_deploy_rate", "api_changes", "downstream_count",
        "max_call_depth", "sync_call_count", "cpu_spike_pct", "mem_spike_pct",
        "error_rate_pct", "pod_restarts",
    ]

    # Req 13: CPU/Memory are reporting-only
    base = {"commit_freq": 10.0, "co_deploy_rate": 0.2, "api_changes": 0, "downstream_count": 0, "max_call_depth": 2, "sync_call_count": 1, "error_rate_pct": 0.0, "pod_restarts": 0}
    r_low = predict_cscore({**base, "cpu_spike_pct": 5.0, "mem_spike_pct": 5.0})
    r_high = predict_cscore({**base, "cpu_spike_pct": 99.9, "mem_spike_pct": 99.9})
    assert r_low["cscore"] == r_high["cscore"]
    assert r_low["ml_cscore"] == r_high["ml_cscore"]

    # Req 12: Dockerfile Phase 3 compatibility
    svc_dir = tmp_path / "svc"
    svc_dir.mkdir()
    (svc_dir / "Dockerfile").write_text("FROM python:3.12\n", encoding="utf-8")
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "df.db"))
    db.init_db()
    repo = db.add_repo("org/df-repo")
    docker_out = {
        "status": "ok",
        "evidence_source": "instrumented_runtime",
        "resourceSpans": _wrap_otlp("svc", [_otlp_span("t1", "s1", "GET /items", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}])]),
        "spans": [],
        "prometheus": {"total_requests": 2, "http_5xx_count": 0, "http_4xx_count": 1, "error_rate_origin": "probe_derived", "cpu_spike_pct": 20.0, "mem_spike_pct": 30.0, "pod_restarts": 0},
        "docker_container_restart_count": 0,
        "route_coverage": {"discovered": 2, "tested": 2, "failed": 0},
    }
    with patch("app.phases.phase3._fetch_pr_service_snapshot", return_value=str(svc_dir)), \
         patch("app.phases.phase3._run_docker_ephemeral_sandbox", return_value=docker_out):
        meta = run_ephemeral_pr_sandbox(1, "org/df-repo", repo["id"], 1, "a" * 40, "svc")
    assert meta["evidence_complete"] is True
    assert meta["features"]["error_rate_pct"] == 0.0
    assert meta["error_rate_source"] == "probe_derived"
    assert meta["error_rate_complete"] is True
