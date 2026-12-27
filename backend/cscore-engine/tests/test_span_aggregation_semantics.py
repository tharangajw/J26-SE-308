"""Regression tests for Phase 3 OTel span aggregation: sync_call_count and max_call_depth semantics."""
from app.phases.phase3 import map_telemetry_to_phase3_features


def _otlp_span(trace_id, span_id, name, kind="SPAN_KIND_SERVER", parent_id="", attrs=None, scope_name="io.opentelemetry.tomcat-10.0"):
    return {
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": parent_id,
        "name": name,
        "kind": kind,
        "startTimeUnixNano": 1_000_000,
        "endTimeUnixNano": 5_000_000,
        "attributes": attrs or [],
    }, scope_name


def _wrap(service_name, items):
    by_scope = {}
    for sp, scope_name in items:
        by_scope.setdefault(scope_name, []).append(sp)
    return [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service_name}}]},
        "scopeSpans": [{"scope": {"name": sname}, "spans": sps} for sname, sps in by_scope.items()],
    }]


def test_http_and_rpc_client_vs_jdbc_exporter_internal_and_unknown_client():
    """Req 1-7: HTTP/RPC CLIENT spans count; JDBC, H2 CALL DATABASE_VERSION, exporter, INTERNAL, and unknown CLIENT do not."""
    items = [
        _otlp_span("t1", "s-srv", "GET /orders", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]),
        # Eligible HTTP CLIENT
        _otlp_span("t1", "s-http", "GET /customers/1", kind="SPAN_KIND_CLIENT", parent_id="s-srv", attrs=[{"key": "http.request.method", "value": {"stringValue": "GET"}}], scope_name="io.opentelemetry.http-client"),
        # Eligible RPC CLIENT
        _otlp_span("t1", "s-rpc", "BillingService/Charge", kind="SPAN_KIND_CLIENT", parent_id="s-srv", attrs=[{"key": "rpc.system", "value": {"stringValue": "grpc"}}, {"key": "rpc.service", "value": {"stringValue": "BillingService"}}], scope_name="io.opentelemetry.grpc-1.6"),
        # Excluded JDBC/H2 DB CLIENT
        _otlp_span("t1", "s-db1", "SELECT orders", kind="SPAN_KIND_CLIENT", parent_id="s-srv", attrs=[{"key": "db.system", "value": {"stringValue": "h2"}}], scope_name="io.opentelemetry.jdbc"),
        _otlp_span("t1", "s-db2", "CALL 96264633.DATABASE_VERSION", kind="SPAN_KIND_CLIENT", attrs=[], scope_name="io.opentelemetry.jdbc"),
        # Excluded Zipkin/OTel exporter CLIENT
        _otlp_span("t1", "s-exp", "POST http://otel-collector:4318/v1/traces", kind="SPAN_KIND_CLIENT", parent_id="s-srv", attrs=[{"key": "http.request.method", "value": {"stringValue": "POST"}}, {"key": "url.full", "value": {"stringValue": "http://otel-collector:4318/v1/traces"}}]),
        # Excluded INTERNAL servlet span
        _otlp_span("t1", "s-int", "ResponseFacade.sendError", kind="SPAN_KIND_INTERNAL", parent_id="s-srv"),
        # Excluded unknown CLIENT span without HTTP/RPC attributes
        _otlp_span("t1", "s-unk", "POST", kind="SPAN_KIND_CLIENT", parent_id="s-srv", attrs=[]),
    ]
    mapped = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("orders-service", items),
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0, "cpu_spike_pct": 12.0, "mem_spike_pct": 25.0},
    })
    assert mapped["features"]["sync_call_count"] == 2
    assert mapped["features"]["max_call_depth"] == 2
    tm = mapped["trace_metadata"]
    assert tm["eligible_http_rpc_client_spans"] == 2
    assert tm["excluded_db_client_spans"] == 2
    assert tm["excluded_exporter_client_spans"] == 1
    assert tm["excluded_non_http_rpc_client_spans"] == 1
    assert tm["excluded_internal_spans"] == 1


def test_call_depth_excludes_internal_and_jdbc_and_preserves_eligible_nesting():
    """Req 8-13: SERVER + HTTP CLIENT increases depth (even across INTERNAL wrapper); INTERNAL/JDBC children do not."""
    # Case A: SERVER -> INTERNAL -> INTERNAL (no outbound HTTP/RPC) -> max_call_depth=1, sync_call_count=0
    items_a = [
        _otlp_span("ta", "a1", "GET /**", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 404}}]),
        _otlp_span("ta", "a2", "DispatcherServlet.doDispatch", kind="SPAN_KIND_INTERNAL", parent_id="a1"),
        _otlp_span("ta", "a3", "ResponseFacade.sendError", kind="SPAN_KIND_INTERNAL", parent_id="a2"),
        _otlp_span("ta", "a4", "SELECT 1", kind="SPAN_KIND_CLIENT", parent_id="a2", attrs=[{"key": "db.system", "value": {"stringValue": "h2"}}]),
    ]
    ma = map_telemetry_to_phase3_features({"resourceSpans": _wrap("svc", items_a), "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0}})
    assert ma["features"]["max_call_depth"] == 1
    assert ma["features"]["sync_call_count"] == 0
    assert ma["evidence_complete"] is True

    # Case B: SERVER -> INTERNAL wrapper -> HTTP CLIENT (with duplicate) -> max_call_depth=2, sync_call_count=1
    items_b = [
        _otlp_span("tb", "b1", "GET /visits", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]),
        _otlp_span("tb", "b2", "VisitController.list", kind="SPAN_KIND_INTERNAL", parent_id="b1"),
        _otlp_span("tb", "b3", "GET /pets", kind="SPAN_KIND_CLIENT", parent_id="b2", attrs=[{"key": "http.request.method", "value": {"stringValue": "GET"}}]),
        _otlp_span("tb", "b3", "GET /pets", kind="SPAN_KIND_CLIENT", parent_id="b2", attrs=[{"key": "http.request.method", "value": {"stringValue": "GET"}}]),  # duplicate
    ]
    mb = map_telemetry_to_phase3_features({"resourceSpans": _wrap("svc", items_b), "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0}})
    assert mb["features"]["max_call_depth"] == 2
    assert mb["features"]["sync_call_count"] == 1
    assert mb["trace_metadata"]["duplicate_spans_removed"] == 1


def test_pr22_jdbc_fixture_and_missing_unclassifiable_telemetry():
    """Req 14-18 & PR #22: PR #22 DB spans do not inflate sync_call_count; unclassifiable/INTERNAL-only stays None/incomplete."""
    # PR #22-like fixture: 11 H2 DB startup spans + 2 GET /actuator/health SERVER + 1 GET /** 404 SERVER + 2 unknown POST CLIENT
    pr22_items = []
    for i in range(11):
        pr22_items.append(_otlp_span(f"db-{i}", f"s-db-{i}", "CALL 96264633.DATABASE_VERSION", kind="SPAN_KIND_CLIENT", attrs=[], scope_name="io.opentelemetry.jdbc"))
    pr22_items.append(_otlp_span("hc-1", "s-hc-1", "GET /actuator/health", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 200}}]))
    pr22_items.append(_otlp_span("nf-1", "s-nf-1", "GET /**", kind="SPAN_KIND_SERVER", attrs=[{"key": "http.response.status_code", "value": {"intValue": 404}}]))
    pr22_items.append(_otlp_span("nf-1", "s-nf-err", "ResponseFacade.sendError", kind="SPAN_KIND_INTERNAL", parent_id="s-nf-1"))
    pr22_items.append(_otlp_span("uk-1", "s-uk-1", "POST", kind="SPAN_KIND_CLIENT", attrs=[]))

    res_pr22 = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("spring-petclinic-visits-service", pr22_items),
        "prometheus": {"total_requests": 3, "http_5xx_count": 0, "http_4xx_count": 2, "pod_restarts": 0, "cpu_spike_pct": 99.69, "mem_spike_pct": 35.47, "error_rate_origin": "probe_derived"},
    })
    assert res_pr22["features"]["sync_call_count"] == 0
    assert res_pr22["features"]["max_call_depth"] == 1
    assert res_pr22["features"]["error_rate_pct"] == 0.0
    assert res_pr22["features"]["pod_restarts"] == 0
    assert res_pr22["features"]["cpu_spike_pct"] == 99.69
    assert res_pr22["features"]["mem_spike_pct"] == 35.47
    assert res_pr22["evidence_complete"] is True

    # Unclassifiable / INTERNAL + DB only -> max_call_depth=None, sync_call_count=None, incomplete!
    only_internal = [
        _otlp_span("ti", "i1", "StartupBean.init", kind="SPAN_KIND_INTERNAL"),
        _otlp_span("ti", "i2", "CALL DATABASE_VERSION", kind="SPAN_KIND_CLIENT", attrs=[{"key": "db.system", "value": {"stringValue": "h2"}}]),
        _otlp_span("ti", "i3", "POST", kind="SPAN_KIND_CLIENT", attrs=[]),
    ]
    res_inc = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("svc", only_internal),
        "prometheus": {"total_requests": 2, "http_5xx_count": 0, "pod_restarts": 0},
    })
    assert res_inc["features"]["max_call_depth"] is None
    assert res_inc["features"]["sync_call_count"] is None
    assert "max_call_depth" in res_inc["missing_features"]
    assert "sync_call_count" in res_inc["missing_features"]
    assert res_inc["evidence_complete"] is False


def test_generic_server_kafka_server_rpc_server_and_legacy_flat_http_span():
    """Generic SERVER without HTTP/RPC attrs and Kafka messaging SERVER are ineligible; RPC SERVER & legacy flat HTTP are eligible."""
    # 1. Generic SPAN_KIND_SERVER with no attributes -> ineligible, incomplete
    res_generic = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("svc", [_otlp_span("tg", "sg1", "CustomTask.run", kind="SPAN_KIND_SERVER", attrs=[])]),
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0},
    })
    assert res_generic["features"]["max_call_depth"] is None
    assert res_generic["features"]["sync_call_count"] is None
    assert res_generic["evidence_complete"] is False

    # 2. Kafka messaging SERVER -> ineligible for HTTP/RPC metrics
    res_kafka = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("svc", [
            _otlp_span(
                "tk", "sk1", "orders.process", kind="SPAN_KIND_SERVER",
                attrs=[{"key": "messaging.system", "value": {"stringValue": "kafka"}}],
                scope_name="io.opentelemetry.kafka-clients-2.6",
            )
        ]),
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0},
    })
    assert res_kafka["features"]["max_call_depth"] is None
    assert res_kafka["features"]["sync_call_count"] is None
    assert res_kafka["evidence_complete"] is False

    # 4. RPC SERVER with valid RPC attributes -> eligible
    res_rpc = map_telemetry_to_phase3_features({
        "resourceSpans": _wrap("svc", [
            _otlp_span(
                "tr", "sr1", "BillingService/Charge", kind="SPAN_KIND_SERVER",
                attrs=[{"key": "rpc.system", "value": {"stringValue": "grpc"}}, {"key": "rpc.service", "value": {"stringValue": "BillingService"}}],
                scope_name="io.opentelemetry.grpc-1.6",
            )
        ]),
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0},
    })
    assert res_rpc["features"]["max_call_depth"] == 1
    assert res_rpc["features"]["sync_call_count"] == 0
    assert res_rpc["evidence_complete"] is True

    # 9. Legacy flat HTTP-verb span (no kind) -> eligible without contradictory excluded_internal_spans
    res_flat = map_telemetry_to_phase3_features({
        "spans": [{"traceId": "tf1", "spanId": "sf1", "name": "GET /api/orders", "status": "OK"}],
        "prometheus": {"error_rate_pct": 0.0, "pod_restarts": 0},
    })
    assert res_flat["features"]["max_call_depth"] == 1
    assert res_flat["features"]["sync_call_count"] == 0
    assert res_flat["trace_metadata"]["excluded_internal_spans"] == 0
    assert res_flat["evidence_complete"] is True
