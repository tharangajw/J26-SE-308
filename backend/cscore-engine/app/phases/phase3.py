"""Phase 3 - Runtime Canary Telemetry: OpenTelemetry Trace & Prometheus Metric Aggregation."""
from collections import defaultdict
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from typing import Any, Optional

import requests

from app.core import db
from app.github.client import API, get_installation_token
from app.services.live_logs import add_log


def _extract_otlp_spans(payload: dict) -> list[dict]:
    """Normalize either flat `spans` list or OTLP `resourceSpans` JSON into flat span dicts."""
    if isinstance(payload.get("spans"), list) and payload["spans"]:
        return payload["spans"]

    extracted: list[dict] = []
    for res_span in payload.get("resourceSpans", []):
        svc_name = "unknown-service"
        for attr in res_span.get("resource", {}).get("attributes", []):
            if attr.get("key") == "service.name":
                svc_name = attr.get("value", {}).get("stringValue") or svc_name

        for scope_span in res_span.get("scopeSpans", []):
            scope_name = str((scope_span.get("scope") or {}).get("name") or "")
            for sp in scope_span.get("spans", []):
                attrs = {}
                for a in sp.get("attributes", []):
                    val_obj = a.get("value", {})
                    if "stringValue" in val_obj:
                        attrs[a.get("key")] = val_obj["stringValue"]
                    elif "intValue" in val_obj:
                        attrs[a.get("key")] = val_obj["intValue"]
                    elif "doubleValue" in val_obj:
                        attrs[a.get("key")] = val_obj["doubleValue"]
                    elif "boolValue" in val_obj:
                        attrs[a.get("key")] = val_obj["boolValue"]

                kind_raw = sp.get("kind", 1)
                is_client = kind_raw in (3, "SPAN_KIND_CLIENT", "CLIENT")
                is_server = kind_raw in (2, "SPAN_KIND_SERVER", "SERVER")
                status_code = sp.get("status", {}).get("code", 0)
                explicit_error = status_code in (2, "STATUS_CODE_ERROR", "ERROR")
                # Support both OTel semconv http.response.status_code and legacy http.status_code
                raw_http_status = attrs.get("http.response.status_code")
                if raw_http_status is None:
                    raw_http_status = attrs.get("http.status_code")
                http_status = None
                if raw_http_status is not None:
                    try:
                        http_status = int(raw_http_status)
                    except (TypeError, ValueError):
                        http_status = None

                # Treat 5xx as server error; 4xx (e.g. 404) is client_error, never a server error
                is_client_error = (http_status is not None and 400 <= http_status < 500)
                is_server_error = (http_status is not None and http_status >= 500) or (explicit_error and not is_client_error)

                op_name = str(sp.get("name") or "unknown")
                http_method = attrs.get("http.request.method") or attrs.get("http.method")
                has_http_semconv = bool(
                    http_method
                    or http_status is not None
                    or any(k in attrs for k in ("url.full", "http.url", "url.path", "http.target", "http.route"))
                    or (is_server and re.match(r"^(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b", op_name))
                )
                has_rpc_semconv = bool(attrs.get("rpc.system") or attrs.get("rpc.service") or attrs.get("rpc.method"))
                has_db_attrs = bool(
                    attrs.get("db.system")
                    or attrs.get("db.statement")
                    or attrs.get("db.query.text")
                    or attrs.get("db.name")
                    or attrs.get("db.operation")
                )
                has_messaging_attrs = any(str(k).startswith("messaging.") for k in attrs)
                if has_db_attrs:
                    span_type = "DB"
                elif has_messaging_attrs:
                    span_type = "MESSAGING"
                elif has_http_semconv:
                    span_type = "SYNC_HTTP"
                elif has_rpc_semconv:
                    span_type = "RPC"
                else:
                    span_type = "INTERNAL"

                start_ns = int(sp.get("startTimeUnixNano", 0) or 0)
                end_ns = int(sp.get("endTimeUnixNano", 0) or 0)
                duration_ms = round((end_ns - start_ns) / 1_000_000, 2) if end_ns > start_ns else 0.0

                extracted.append({
                    "traceId": sp.get("traceId", "default-trace"),
                    "spanId": sp.get("spanId", ""),
                    "parentSpanId": sp.get("parentSpanId", ""),
                    "service": attrs.get("peer.service") or svc_name,
                    "operation": op_name,
                    "durationMs": duration_ms,
                    "kind": "CLIENT" if is_client else ("SERVER" if is_server else "INTERNAL"),
                    "type": span_type,
                    "status": "ERROR" if is_server_error else ("CLIENT_ERROR" if is_client_error else "OK"),
                    "httpStatusCode": http_status,
                    "scopeName": scope_name,
                    "attributes": attrs,
                })
    return extracted


_HEALTH_PATH_RE = re.compile(
    r"(?:^|\s|/)(?:actuator/health(?:/\S*)?|healthz?|readyz?|livez?)(?:\?|\s|$)",
    re.IGNORECASE,
)
_DB_INIT_OP_RE = re.compile(
    r"\b(?:database_version|current_schema|database_isolation_level|drop\s+table|create\s+table|alter\s+table|flyway|liquibase)\b",
    re.IGNORECASE,
)
_EXPORTER_RE = re.compile(
    r"(?:/v1/(?:traces|metrics|logs)|/api/v2/spans|otel-collector|zipkin|jaeger|:4317\b|:4318\b|:9411\b|batchspanprocessor|spanexporter)",
    re.IGNORECASE,
)


def _span_text(sp: dict) -> str:
    attrs = sp.get("attributes") if isinstance(sp.get("attributes"), dict) else {}
    parts = [
        str(sp.get("operation") or ""),
        str(sp.get("service") or ""),
        str(attrs.get("http.route") or ""),
        str(attrs.get("url.path") or ""),
        str(attrs.get("http.target") or ""),
        str(attrs.get("url.full") or ""),
        str(attrs.get("http.url") or ""),
        str(attrs.get("server.address") or ""),
        str(attrs.get("peer.service") or ""),
        str(attrs.get("db.statement") or ""),
    ]
    return " ".join(p for p in parts if p)


def _is_health_check_span(sp: dict) -> bool:
    return bool(_HEALTH_PATH_RE.search(_span_text(sp)))


_DB_SCOPE_RE = re.compile(r"(?:jdbc|hikari|hibernate|jpa|sql|mongo|redis|database|h2)", re.IGNORECASE)
_EXPORTER_SCOPE_RE = re.compile(r"(?:exporter|batchspanprocessor|zipkin|otlp)", re.IGNORECASE)
_MESSAGING_SCOPE_RE = re.compile(r"(?:kafka|rabbitmq|amqp|jms|sqs|sns|pubsub|nats|pulsar)", re.IGNORECASE)
_HTTP_VERB_PATH_RE = re.compile(r"^(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+/\S*", re.IGNORECASE)


def _is_messaging_span(sp: dict) -> bool:
    attrs = sp.get("attributes") if isinstance(sp.get("attributes"), dict) else {}
    scope_name = str(sp.get("scopeName") or "")
    if str(sp.get("type") or "").upper() == "MESSAGING":
        return True
    if any(str(k).startswith("messaging.") for k in attrs):
        return True
    if _MESSAGING_SCOPE_RE.search(scope_name):
        return True
    return False


def _is_startup_or_db_init_span(sp: dict) -> bool:
    attrs = sp.get("attributes") if isinstance(sp.get("attributes"), dict) else {}
    op = str(sp.get("operation") or "")
    scope_name = str(sp.get("scopeName") or "")
    if str(sp.get("type") or "").upper() == "DB":
        return True
    if any(k in attrs for k in ("db.system", "db.statement", "db.query.text", "db.name", "db.operation")):
        return True
    if _DB_SCOPE_RE.search(scope_name):
        return True
    if _DB_INIT_OP_RE.search(op) or _DB_INIT_OP_RE.search(str(attrs.get("db.statement") or "")):
        return True
    return False


def _is_exporter_span(sp: dict) -> bool:
    scope_name = str(sp.get("scopeName") or "")
    if _EXPORTER_SCOPE_RE.search(scope_name):
        return True
    return bool(_EXPORTER_RE.search(_span_text(sp)))


def _is_http_or_rpc_comm_span(sp: dict) -> bool:
    """Return True only when span is a confidently identified HTTP or RPC communication span (not DB/exporter/messaging/internal)."""
    if _is_startup_or_db_init_span(sp) or _is_exporter_span(sp) or _is_messaging_span(sp):
        return False
    kind = str(sp.get("kind") or "").upper()
    span_type = str(sp.get("type") or "").upper()
    attrs = sp.get("attributes") if isinstance(sp.get("attributes"), dict) else {}
    op = str(sp.get("operation") or sp.get("name") or "")

    has_http_attrs = any(
        k in attrs
        for k in ("http.request.method", "http.method", "http.response.status_code", "http.status_code", "url.full", "http.url", "url.path", "http.target", "http.route")
    )
    has_rpc_attrs = bool(attrs.get("rpc.system") or attrs.get("rpc.service") or attrs.get("rpc.method"))

    if kind in ("INTERNAL", "SPAN_KIND_INTERNAL", "PRODUCER", "SPAN_KIND_PRODUCER", "CONSUMER", "SPAN_KIND_CONSUMER"):
        return False
    if span_type in ("SYNC_HTTP", "HTTP", "RPC", "GRPC"):
        return True
    if has_http_attrs or has_rpc_attrs:
        return True
    if (not kind or kind in ("SERVER", "SPAN_KIND_SERVER")) and _HTTP_VERB_PATH_RE.match(op):
        return True
    return False


def _compute_comm_depths(spans: list[dict], eligible_ids: set[str]) -> tuple[dict[str, int], int, bool]:
    """Compute HTTP/RPC communication call depth across eligible spans only.

    Walks past non-eligible intermediate spans (e.g. INTERNAL servlet wrappers) to the nearest
    eligible ancestor so internal nesting never inflates max_call_depth.
    """
    by_id = {s.get("spanId"): s for s in spans if s.get("spanId")}
    depths: dict[str, int] = {}
    missing_parent_count = 0
    cycle_detected = False

    for sp in spans:
        pid = sp.get("parentSpanId") or ""
        if pid and pid not in by_id:
            missing_parent_count += 1

    def depth_of(span_id: str, visiting: frozenset[str]) -> int:
        nonlocal cycle_detected
        if span_id in depths:
            return depths[span_id]
        span = by_id.get(span_id)
        if not span:
            return 0
        if isinstance(span.get("depth"), (int, float)) and span["depth"] > 0 and span_id in eligible_ids:
            depths[span_id] = int(span["depth"])
            return depths[span_id]
        parent_id = span.get("parentSpanId") or ""
        if parent_id in visiting:
            cycle_detected = True
            return 1 if span_id in eligible_ids else 0
        parent_depth = depth_of(parent_id, visiting | {span_id}) if (parent_id and parent_id in by_id) else 0
        d = parent_depth + (1 if span_id in eligible_ids else 0)
        if span_id in eligible_ids:
            depths[span_id] = max(d, 1)
        return d

    for sid in eligible_ids:
        depth_of(sid, frozenset())
    return depths, missing_parent_count, cycle_detected


def aggregate_otel_traces(spans: list[dict]) -> dict[str, Any]:
    """Deduplicate and aggregate OTel spans into HTTP/RPC depth, outbound calls, and inbound request error rate."""
    if not spans:
        return {
            "max_call_depth": None,
            "sync_call_count": None,
            "trace_error_rate_pct": None,
            "span_error_rate_pct": None,
            "normalized_spans": [],
            "trace_complete": False,
            "duplicate_spans_removed": 0,
            "missing_parent_spans": 0,
            "cycle_detected": False,
            "outbound_error_count": 0,
            "excluded_error_spans": [],
            "eligible_http_rpc_client_spans": 0,
            "excluded_db_client_spans": 0,
            "excluded_exporter_client_spans": 0,
            "excluded_non_http_rpc_client_spans": 0,
            "excluded_internal_spans": 0,
            "metric_note": "No OpenTelemetry spans available.",
        }

    # Deduplicate spans by (traceId, spanId)
    unique_spans: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()
    duplicate_count = 0
    for idx, sp in enumerate(spans):
        tid = str(sp.get("traceId") or "trace-0")
        sid = str(sp.get("spanId") or f"sp-{idx + 1}")
        key = (tid, sid)
        if key in seen_keys:
            duplicate_count += 1
            continue
        seen_keys.add(key)
        unique_spans.append({**sp, "traceId": tid, "spanId": sid})

    def _classify_span_role(sp: dict) -> tuple[bool, bool, bool]:
        kind = str(sp.get("kind") or "").upper()
        op = str(sp.get("operation") or sp.get("name") or "")
        span_type = str(sp.get("type") or "").upper()
        parent_id = sp.get("parentSpanId") or ""
        is_server = kind in ("SERVER", "SPAN_KIND_SERVER") or (
            not kind and bool(_HTTP_VERB_PATH_RE.match(op))
        )
        is_client = kind in ("CLIENT", "SPAN_KIND_CLIENT", "PRODUCER", "SPAN_KIND_PRODUCER")
        is_outbound_kind = is_client or (
            not is_server and bool(parent_id) and span_type in ("SYNC_HTTP", "HTTP", "RPC", "GRPC")
        )
        return is_server, is_client, is_outbound_kind

    eligible_comm_ids: set[str] = set()
    for sp in unique_spans:
        is_server, _, is_outbound_kind = _classify_span_role(sp)
        if (is_server or is_outbound_kind) and _is_http_or_rpc_comm_span(sp):
            eligible_comm_ids.add(sp["spanId"])

    computed_depths, missing_parents, cycle_detected = _compute_comm_depths(unique_spans, eligible_comm_ids)
    traces_outbound_counts: dict[str, int] = defaultdict(int)
    app_traces_seen: set[str] = set()
    failed_app_traces: set[str] = set()
    excluded_error_spans: list[dict[str, Any]] = []
    outbound_error_count = 0
    eligible_http_rpc_client_spans = 0
    excluded_db_client_spans = 0
    excluded_exporter_client_spans = 0
    excluded_non_http_rpc_client_spans = 0
    excluded_internal_spans = 0
    max_depth: Optional[int] = None
    error_spans = 0
    normalized_spans: list[dict] = []

    for sp in unique_spans:
        trace_id = sp["traceId"]
        span_id = sp["spanId"]
        span_type = str(sp.get("type") or "").upper()
        kind = str(sp.get("kind") or "").upper()
        is_server, is_client, is_outbound_kind = _classify_span_role(sp)
        is_health = _is_health_check_span(sp)
        is_startup_db = _is_startup_or_db_init_span(sp)
        is_exporter = _is_exporter_span(sp)
        is_comm = span_id in eligible_comm_ids

        is_eligible_outbound = is_comm and is_outbound_kind
        if is_eligible_outbound:
            traces_outbound_counts[trace_id] += 1
            eligible_http_rpc_client_spans += 1
        elif is_client:
            if is_startup_db:
                excluded_db_client_spans += 1
            elif is_exporter:
                excluded_exporter_client_spans += 1
            else:
                excluded_non_http_rpc_client_spans += 1
        elif not is_comm and not is_server:
            excluded_internal_spans += 1

        depth = int(sp.get("depth") or computed_depths.get(span_id, 1)) if is_comm else 0
        if is_comm:
            max_depth = depth if max_depth is None else max(max_depth, depth)

        raw_status = str(sp.get("status") or "OK").upper()
        http_code = sp.get("httpStatusCode")
        is_4xx = isinstance(http_code, int) and 400 <= http_code < 500
        is_5xx = isinstance(http_code, int) and http_code >= 500
        is_err = (not is_4xx) and (
            raw_status == "ERROR"
            or sp.get("isError") is True
            or is_5xx
        )
        if is_err:
            error_spans += 1
            status = "ERROR"
        elif raw_status == "CLIENT_ERROR" or is_4xx:
            status = "CLIENT_ERROR"
        else:
            status = "OK"

        is_inbound_app_request = is_server and not is_health and not is_startup_db and not is_exporter

        if is_inbound_app_request:
            app_traces_seen.add(trace_id)
            if status == "ERROR":
                failed_app_traces.add(trace_id)
        elif status == "ERROR":
            if is_client:
                outbound_error_count += 1
                category = "outbound_client"
            elif is_exporter:
                category = "telemetry_exporter"
            elif is_startup_db:
                category = "startup_db_init"
            elif is_health:
                category = "health_check"
            else:
                category = "non_server_span"
            excluded_error_spans.append({
                "traceId": trace_id,
                "spanId": span_id,
                "operation": sp.get("operation", "request"),
                "kind": kind or "UNKNOWN",
                "category": category,
            })

        norm_type = (
            "DB" if is_startup_db else (
                "RPC" if span_type in ("RPC", "GRPC") else (
                    "SYNC_HTTP" if is_eligible_outbound else ("INTERNAL" if not is_comm else (span_type or "INTERNAL"))
                )
            )
        )
        normalized_spans.append({
            "spanId": span_id,
            "traceId": trace_id,
            "service": sp.get("service", "unknown"),
            "operation": sp.get("operation", "request"),
            "durationMs": float(sp.get("durationMs", 0.0) or 0.0),
            "depth": depth,
            "kind": kind or ("CLIENT" if is_eligible_outbound else "INTERNAL"),
            "type": norm_type,
            "status": status,
            "httpStatusCode": http_code,
        })

    if eligible_comm_ids:
        max_outbound_calls: Optional[int] = max(traces_outbound_counts.values()) if traces_outbound_counts else 0
    else:
        max_outbound_calls = None
        max_depth = None

    total_app_traces = len(app_traces_seen)
    request_error_rate = round((len(failed_app_traces) / total_app_traces) * 100.0, 2) if total_app_traces > 0 else None
    span_error_rate = round((error_spans / len(unique_spans)) * 100.0, 2)

    return {
        "max_call_depth": max_depth,
        "sync_call_count": max_outbound_calls,
        "trace_error_rate_pct": request_error_rate,
        "span_error_rate_pct": span_error_rate,
        "normalized_spans": normalized_spans[:50],
        "trace_complete": missing_parents == 0 and not cycle_detected and bool(eligible_comm_ids),
        "duplicate_spans_removed": duplicate_count,
        "missing_parent_spans": missing_parents,
        "cycle_detected": cycle_detected,
        "outbound_error_count": outbound_error_count,
        "excluded_error_spans": excluded_error_spans[:25],
        "eligible_http_rpc_client_spans": eligible_http_rpc_client_spans,
        "excluded_db_client_spans": excluded_db_client_spans,
        "excluded_exporter_client_spans": excluded_exporter_client_spans,
        "excluded_non_http_rpc_client_spans": excluded_non_http_rpc_client_spans,
        "excluded_internal_spans": excluded_internal_spans,
        "metric_note": (
            "sync_call_count counts eligible outbound HTTP/RPC CLIENT spans per trace; "
            "max_call_depth measures HTTP/RPC SERVER/CLIENT nesting (excluding JDBC, exporter, and INTERNAL spans)."
        ),
    }


def aggregate_prometheus_metrics(prom: dict) -> dict[str, Any]:
    """Extract Prometheus / K8s telemetry while distinguishing missing metrics from genuine zero."""
    if not prom:
        return {
            "cpu_spike_pct": None,
            "mem_spike_pct": None,
            "error_rate_pct": None,
            "pod_restarts": None,
            "client_4xx_rate_pct": None,
            "prometheus_status": "unavailable",
            "missing_metrics": ["cpu_spike_pct", "mem_spike_pct", "error_rate_pct", "pod_restarts"],
            "counter_reset_detected": False,
            "denominators": {},
        }

    if prom.get("error") or prom.get("query_error"):
        return {
            "cpu_spike_pct": None,
            "mem_spike_pct": None,
            "error_rate_pct": None,
            "pod_restarts": None,
            "client_4xx_rate_pct": None,
            "prometheus_status": "error",
            "error": str(prom.get("error") or prom.get("query_error")),
            "missing_metrics": ["cpu_spike_pct", "mem_spike_pct", "error_rate_pct", "pod_restarts"],
            "counter_reset_detected": False,
            "denominators": {},
        }

    missing: list[str] = []

    raw_cpu = prom.get("cpu_spike_pct") if prom.get("cpu_spike_pct") is not None else prom.get("cpu_usage_pct")
    if raw_cpu is None:
        missing.append("cpu_spike_pct")
        cpu = None
    else:
        cpu = round(float(raw_cpu), 2)

    raw_mem = prom.get("mem_spike_pct") if prom.get("mem_spike_pct") is not None else prom.get("memory_usage_pct")
    if raw_mem is None:
        missing.append("mem_spike_pct")
        mem = None
    else:
        mem = round(float(raw_mem), 2)

    client_4xx_rate = None
    error_rate_origin = "unavailable"
    if prom.get("error_rate_pct") is not None:
        err_rate = round(float(prom["error_rate_pct"]), 2)
        error_rate_origin = prom.get("error_rate_origin") or "prometheus_metrics"
    elif prom.get("total_requests") is not None:
        total_req = float(prom["total_requests"])
        if total_req > 0:
            err_5xx = float(prom.get("http_5xx_count") or 0.0)
            err_4xx = float(prom.get("http_4xx_count") or 0.0)
            err_rate = round((err_5xx / total_req) * 100.0, 2)
            client_4xx_rate = round((err_4xx / total_req) * 100.0, 2)
            error_rate_origin = prom.get("error_rate_origin") or "prometheus_metrics"
        else:
            missing.append("error_rate_pct")
            err_rate = None
    else:
        missing.append("error_rate_pct")
        err_rate = None

    # Restart delta handling (supports window start/end counters + counter resets)
    counter_reset = False
    if prom.get("pod_restarts_end") is not None and prom.get("pod_restarts_start") is not None:
        start_r = int(prom["pod_restarts_start"])
        end_r = int(prom["pod_restarts_end"])
        if end_r >= start_r:
            restarts = end_r - start_r
        else:
            counter_reset = True
            restarts = end_r
    elif prom.get("pod_restarts") is not None:
        restarts = int(prom["pod_restarts"])
    elif prom.get("kube_pod_container_status_restarts_total") is not None:
        restarts = int(prom["kube_pod_container_status_restarts_total"])
    else:
        missing.append("pod_restarts")
        restarts = None

    status = "partial" if missing else "available"
    return {
        "cpu_spike_pct": cpu,
        "mem_spike_pct": mem,
        "error_rate_pct": err_rate,
        "error_rate_origin": error_rate_origin,
        "pod_restarts": restarts,
        "client_4xx_rate_pct": client_4xx_rate,
        "prometheus_status": status,
        "missing_metrics": missing,
        "counter_reset_detected": counter_reset,
        "denominators": {
            "cpu": prom.get("cpu_denominator", "container_limit_pct_if_configured"),
            "memory": prom.get("mem_denominator", "container_limit_pct_if_configured"),
        },
    }


def map_telemetry_to_phase3_features(payload: dict) -> dict[str, Any]:
    """Convert raw OTel + Prometheus/K8s payload into Phase 3 features and availability metadata."""
    spans = _extract_otlp_spans(payload)
    trace_agg = aggregate_otel_traces(spans)
    prom_agg = aggregate_prometheus_metrics(payload.get("prometheus") or payload.get("metrics") or {})

    max_call_depth = (
        int(payload["max_call_depth"])
        if payload.get("max_call_depth") is not None
        else trace_agg["max_call_depth"]
    )
    sync_call_count = (
        int(payload["sync_call_count"])
        if payload.get("sync_call_count") is not None
        else trace_agg["sync_call_count"]
    )

    error_rate_pct = prom_agg["error_rate_pct"]
    if error_rate_pct is not None:
        error_rate_source = prom_agg.get("error_rate_origin") or "prometheus_metrics"
    elif trace_agg["trace_error_rate_pct"] is not None:
        error_rate_pct = trace_agg["trace_error_rate_pct"]
        error_rate_source = "otel_server_traces"
    else:
        error_rate_source = "unavailable"

    missing_features: list[str] = []
    if max_call_depth is None:
        missing_features.append("max_call_depth")
    if sync_call_count is None:
        missing_features.append("sync_call_count")
    if error_rate_pct is None:
        missing_features.append("error_rate_pct")
    if prom_agg["pod_restarts"] is None:
        missing_features.append("pod_restarts")

    features = {
        "max_call_depth": max_call_depth,
        "sync_call_count": sync_call_count,
        "cpu_spike_pct": prom_agg["cpu_spike_pct"] if prom_agg["cpu_spike_pct"] is not None else 0.0,
        "mem_spike_pct": prom_agg["mem_spike_pct"] if prom_agg["mem_spike_pct"] is not None else 0.0,
        "error_rate_pct": error_rate_pct,
        "pod_restarts": prom_agg["pod_restarts"] if prom_agg["pod_restarts"] is not None else 0,
    }

    has_traces = bool(trace_agg["normalized_spans"])
    has_prom = prom_agg["prometheus_status"] in ("available", "partial")
    if has_traces and has_prom and error_rate_pct is not None:
        evidence_source = "instrumented_runtime"
    elif has_traces and has_prom:
        evidence_source = "partial_runtime_no_error_rate"
    elif has_traces:
        evidence_source = "distributed_trace"
    elif has_prom:
        evidence_source = "prometheus_metrics"
    else:
        evidence_source = "unavailable"

    from app.core.provenance import make_provenance

    feature_provenance = {
        "max_call_depth": make_provenance(
            "max_call_depth",
            max_call_depth if has_traces else None,
            source="otel_traces" if has_traces else "unavailable",
            method="span_tree_depth",
            status="complete" if (has_traces and trace_agg["trace_complete"]) else ("partial" if has_traces else "unavailable"),
            fallback_reason=None if has_traces else "No distributed trace spans observed",
        ).to_dict(),
        "sync_call_count": make_provenance(
            "sync_call_count",
            sync_call_count if has_traces else None,
            source="otel_traces" if has_traces else "unavailable",
            method="http_rpc_client_spans",
            status="complete" if (has_traces and trace_agg["trace_complete"]) else ("partial" if has_traces else "unavailable"),
            fallback_reason=None if has_traces else "No distributed trace spans observed",
        ).to_dict(),
        "error_rate_pct": make_provenance(
            "error_rate_pct",
            error_rate_pct,
            source=error_rate_source,
            method="http_probes" if error_rate_source == "probe_derived" else ("server_span_errors" if error_rate_source == "trace_server_spans" else "none"),
            status="complete" if error_rate_pct is not None else "unavailable",
            fallback_reason=None if error_rate_pct is not None else "No valid HTTP probe or server-span error rate",
        ).to_dict(),
        "pod_restarts": make_provenance(
            "pod_restarts",
            prom_agg["pod_restarts"],
            source="prometheus_kube_metrics" if prom_agg["pod_restarts"] is not None else "unavailable",
            method="kube_pod_container_status_restarts_total",
            status="complete" if prom_agg["pod_restarts"] is not None else "unavailable",
            fallback_reason=None if prom_agg["pod_restarts"] is not None else "Kubernetes pod restart metrics unavailable",
        ).to_dict(),
    }

    return {
        "features": features,
        "missing_features": missing_features,
        "evidence_complete": len(missing_features) == 0 and trace_agg["trace_complete"] if has_traces else (len(missing_features) == 0 and has_prom),
        "evidence_source": evidence_source,
        "error_rate_source": error_rate_source,
        "error_rate_complete": error_rate_pct is not None,
        "feature_provenance": feature_provenance,
        "normalized_spans": trace_agg["normalized_spans"],
        "trace_metadata": {
            "trace_complete": trace_agg["trace_complete"],
            "duplicate_spans_removed": trace_agg["duplicate_spans_removed"],
            "missing_parent_spans": trace_agg["missing_parent_spans"],
            "cycle_detected": trace_agg["cycle_detected"],
            "span_error_rate_pct": trace_agg["span_error_rate_pct"],
            "request_error_rate_pct": trace_agg["trace_error_rate_pct"],
            "outbound_error_count": trace_agg.get("outbound_error_count", 0),
            "excluded_error_spans": trace_agg.get("excluded_error_spans", []),
            "eligible_http_rpc_client_spans": trace_agg.get("eligible_http_rpc_client_spans", 0),
            "excluded_db_client_spans": trace_agg.get("excluded_db_client_spans", 0),
            "excluded_exporter_client_spans": trace_agg.get("excluded_exporter_client_spans", 0),
            "excluded_non_http_rpc_client_spans": trace_agg.get("excluded_non_http_rpc_client_spans", 0),
            "excluded_internal_spans": trace_agg.get("excluded_internal_spans", 0),
            "metric_note": trace_agg["metric_note"],
        },
        "prometheus_metrics": prom_agg,
    }


def _is_safe_tar_member(member: tarfile.TarInfo) -> bool:
    """Reject symlinks, hardlinks, special device/FIFO nodes, absolute paths, and '..' traversal."""
    if member.issym() or member.islnk() or member.isfifo() or member.ischr() or member.isblk() or member.isdev():
        return False
    norm = member.name.replace("\\", "/")
    if norm.startswith("/") or ".." in norm.split("/"):
        return False
    return True


def _fetch_pr_service_snapshot(
    installation_id: int, full_name: str, head_sha: str, service: str, dest_dir: str
) -> Optional[str]:
    """Download PR tarball via GitHub App Installation Token and safely extract service folder."""
    token = get_installation_token(installation_id)
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
    r = requests.get(f"{API}/repos/{full_name}/tarball/{head_sha}", headers=headers, timeout=60)
    r.raise_for_status()

    service_root = None
    abs_dest = os.path.abspath(dest_dir)

    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not _is_safe_tar_member(member):
                raise ValueError(f"Unsafe tar archive member rejected: {member.name}")
            parts = member.name.split("/", 1)
            if len(parts) < 2:
                continue
            rel = parts[1].replace("\\", "/").strip("/")
            if not rel:
                continue
            if rel == service or rel.startswith(f"{service}/"):
                target_path = os.path.abspath(os.path.join(abs_dest, rel))
                if not target_path.startswith(abs_dest + os.sep):
                    raise ValueError(f"Tar path traversal rejected: {member.name}")
                if member.isdir():
                    os.makedirs(target_path, exist_ok=True)
                elif member.isfile():
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    src = tf.extractfile(member)
                    if src:
                        with open(target_path, "wb") as out:
                            out.write(src.read())
                service_root = os.path.join(abs_dest, service)

    return service_root if service_root and os.path.isdir(service_root) else None


def _extract_routes(service_dir: str) -> list[tuple[str, str]]:
    """Extract common HTTP routes (method, path) across supported technology stacks."""
    from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY

    routes: list[tuple[str, str]] = [("GET", "/health"), ("GET", "/")]
    seen = set(routes)

    def _add(method: str, path: str):
        pair = (method.upper(), path)
        if pair not in seen:
            seen.add(pair)
            routes.append(pair)

    rel_paths: list[str] = []
    contents: dict[str, str] = {}
    supported_exts = (".java", ".kt", ".js", ".ts", ".py", ".go", ".cs")
    for root, _, files in os.walk(service_dir):
        if any(skip in root for skip in ("node_modules", ".venv", "__pycache__", ".git", "target", "bin", "obj")):
            continue
        for fname in files:
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, service_dir).replace("\\", "/")
            rel_paths.append(rel)
            if fname.endswith(supported_exts) and len(contents) < 40:
                try:
                    contents[rel] = open(fpath, encoding="utf-8", errors="ignore").read()
                except OSError:
                    pass

    if rel_paths:
        # Extract across all matching language adapters so polyglot services keep full route coverage
        for aid in DEFAULT_ADAPTER_REGISTRY.list_adapters():
            if aid == "generic":
                continue
            adapter = DEFAULT_ADAPTER_REGISTRY.get_adapter(aid)
            inv = adapter.extract_routes(contents)
            for r in inv.routes:
                _add(r.get("method", "GET"), r.get("path", "/"))
        if len(routes) <= 2:
            generic = DEFAULT_ADAPTER_REGISTRY.get_adapter("generic")
            for r in generic.extract_routes(contents).routes:
                _add(r.get("method", "GET"), r.get("path", "/"))

    return routes[:12]


def _run_local_process_sandbox(service_dir: str, service: str) -> Optional[dict[str, Any]]:
    """Attempt non-Docker/non-K8s local process execution & HTTP probing for runnable Python/Node services.

    Returns probe_derived error_rate_pct and process_restart_count (kept strictly separate
    from Kubernetes pod_restarts). Returns None if no runnable entrypoint starts cleanly.
    """
    import socket
    import subprocess
    import sys
    import time
    import urllib.error
    import urllib.request

    py_candidates = ("app.py", "main.py", "server.py", "run.py")
    node_candidates = ("server.js", "index.js", "app.js")
    cmd: Optional[list[str]] = None
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    for fname in py_candidates:
        fpath = os.path.join(service_dir, fname)
        if os.path.isfile(fpath):
            cmd = [sys.executable, fpath]
            break
    if cmd is None:
        for fname in node_candidates:
            fpath = os.path.join(service_dir, fname)
            if os.path.isfile(fpath) and shutil.which("node"):
                cmd = ["node", fpath]
                break
    if cmd is None:
        return None

    env = dict(os.environ)
    env["PORT"] = str(port)
    env["CSCORE_PORT"] = str(port)
    env["FLASK_RUN_PORT"] = str(port)
    env["HOST"] = "127.0.0.1"
    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=service_dir,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 2.5
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return None
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                    ready = True
                    break
            except OSError:
                time.sleep(0.1)
        if not ready:
            return None

        routes = _extract_routes(service_dir)
        tested = 0
        failed = 0
        for method, path in routes[:6]:
            if method != "GET":
                continue
            url = f"http://127.0.0.1:{port}{path}"
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    tested += 1
                    if resp.status >= 500:
                        failed += 1
            except urllib.error.HTTPError as he:
                tested += 1
                if he.code >= 500:
                    failed += 1
            except Exception:
                tested += 1
                failed += 1

        if tested == 0:
            return None

        err_pct = round((failed / tested) * 100.0, 2)
        return {
            "status": "ok",
            "evidence_source": "local_process_probe",
            "traces": [],
            "prometheus": {
                "error_rate_pct": err_pct,
                "error_rate_origin": "probe_derived",
            },
            "probe_error_rate_pct": err_pct,
            "route_coverage": {"discovered": len(routes), "tested": tested, "failed": failed},
            "process_restart_count": 0 if proc.poll() is None else 1,
        }
    except Exception:
        return None
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except Exception:
                proc.kill()


def _probe_extracted_service(service_dir: str, service: str, downstream_services: list[str]) -> dict[str, Any]:
    """Static source-code estimation when Docker runtime sandbox is unavailable (never labeled as runtime)."""
    sync_calls = 0
    has_5xx_fault = False
    has_crash_fault = False
    has_nplus1_loop = False

    http_call_re = re.compile(
        r"(?:axios\.|fetch\(|requests\.|httpx\.|http\.get|http\.post|urllib\.request|RestTemplate|WebClient)"
    )
    err_5xx_re = re.compile(
        r"(?:\.status\(\s*5\d{2}\s*\)|sendStatus\(\s*5\d{2}\s*\)|status_code\s*=\s*5\d{2}|"
        r"abort\(\s*5\d{2}\s*\)|INTERNAL_SERVER_ERROR|StatusInternalServerError)"
    )
    crash_re = re.compile(
        r"(?:process\.exit\(\s*[1-9]\d*\s*\)|sys\.exit\(\s*[1-9]\d*\s*\)|os\.Exit\(\s*[1-9]\d*\s*\)|"
        r"throw\s+new\s+Error\(|raise\s+\w*Error\(|panic\()"
    )
    loop_call_re = re.compile(
        r"(?:for\s*\(|for\s+\w+\s+in\s+|while\s*\(|\.forEach\s*\(|\.map\s*\()[\s\S]{0,250}"
        r"(?:axios\.|fetch\(|requests\.|httpx\.|http\.get|http\.post)"
    )

    for root, _, files in os.walk(service_dir):
        if "node_modules" in root or ".venv" in root:
            continue
        for fname in files:
            if fname.endswith((".js", ".ts", ".py", ".go", ".java")):
                fpath = os.path.join(root, fname)
                try:
                    text = open(fpath, encoding="utf-8", errors="ignore").read()
                    sync_calls += len(http_call_re.findall(text))
                    if err_5xx_re.search(text):
                        has_5xx_fault = True
                    if crash_re.search(text):
                        has_crash_fault = True
                    if loop_call_re.search(text):
                        has_nplus1_loop = True
                except OSError:
                    pass

    if has_nplus1_loop:
        sync_calls = max(sync_calls, 8)
    call_depth = 1 + (1 if downstream_services else 0) + (
        2 if (has_nplus1_loop or sync_calls > 4) else (1 if sync_calls > 0 else 0)
    )

    spans = [
        {"traceId": "pr-static-est", "spanId": "sp-1", "parentSpanId": "", "service": "gateway", "operation": f"HTTP -> {service}", "durationMs": 420.0 if has_5xx_fault else 28.0, "kind": "SERVER", "type": "SYNC_HTTP", "status": "ERROR" if (has_5xx_fault or has_crash_fault) else "OK"},
        {"traceId": "pr-static-est", "spanId": "sp-2", "parentSpanId": "sp-1", "service": service, "operation": "HTTP 5xx Fault (Estimated)" if has_5xx_fault else ("CrashLoop (Estimated)" if has_crash_fault else "service-handler"), "durationMs": 390.0 if has_5xx_fault else 19.0, "kind": "INTERNAL", "type": "INTERNAL", "status": "ERROR" if (has_5xx_fault or has_crash_fault) else "OK"},
    ]
    for idx, ds in enumerate(downstream_services[:3]):
        spans.append({
            "traceId": "pr-static-est",
            "spanId": f"sp-{idx + 3}",
            "parentSpanId": "sp-2",
            "service": ds,
            "operation": f"HTTP -> {ds}",
            "durationMs": 15.0,
            "kind": "CLIENT",
            "type": "SYNC_HTTP",
            "status": "OK",
        })

    return {
        "spans": spans,
        "prometheus": {
            "cpu_spike_pct": 68.0 if (has_nplus1_loop or has_crash_fault) else 18.0,
            "mem_spike_pct": 85.0 if has_crash_fault else 30.0,
            "error_rate_pct": 100.0 if has_crash_fault else (25.0 if has_5xx_fault else 0.0),
            "pod_restarts": 3 if has_crash_fault else 0,
        },
        "max_call_depth": max(call_depth, max(s["depth"] if "depth" in s else 1 for s in spans)),
        "sync_call_count": max(sync_calls, len(downstream_services)),
        "evidence_source": "static_estimation",
    }


def _sanitize_docker_id(val: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "-", val.lower())


def _parse_docker_stats(stats_line: str) -> tuple[Optional[float], Optional[float]]:
    """Parse `docker stats --no-stream --format '{{.CPUPerc}} {{.MemPerc}}'` output."""
    parts = (stats_line or "").strip().split()
    if len(parts) < 2:
        return None, None
    try:
        cpu = round(float(parts[0].rstrip("%")), 2)
        mem = round(float(parts[1].rstrip("%")), 2)
        return cpu, mem
    except ValueError:
        return None, None


def _parse_otel_file_export(raw_jsonl: str) -> list[dict]:
    """Parse newline-delimited OTLP ExportTraceServiceRequest JSON lines into resourceSpans."""
    resource_spans: list[dict] = []
    for line in (raw_jsonl or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("resourceSpans"), list):
                resource_spans.extend(obj["resourceSpans"])
        except json.JSONDecodeError:
            continue
    return resource_spans


def _run_docker_ephemeral_sandbox(
    service_dir: str,
    service: str,
    pr_number: int,
    repo_id: int = 0,
    head_sha: str = "head",
    startup_timeout_s: float = 10.0,
    enable_telemetry_sidecar: Optional[bool] = None,
) -> Optional[dict[str, Any]]:
    """Build and run PR Dockerfile in a hardened ephemeral container.

    Modes:
    - Isolated health-only (`--network none`, default unless `CSCORE_SANDBOX_TELEMETRY=true`
      or `enable_telemetry_sidecar=True`): verifies build/startup/OOM/exit without telemetry.
    - Isolated internal telemetry bridge (`docker network create --internal`): attaches an
      ephemeral OTel Collector sidecar, smoke-probes discovered routes internally, collects
      `docker stats` + OTLP `resourceSpans`, and tears down all containers & network.
    """
    dockerfile = os.path.join(service_dir, "Dockerfile")
    if not os.path.exists(dockerfile) or not shutil.which("docker"):
        return None

    # Distinguish unreachable Docker daemon (e.g. Windows dockerDesktopLinuxEngine pipe down)
    # from a genuine application Dockerfile build failure.
    try:
        info_proc = subprocess.run(
            ["docker", "info"],
            capture_output=True, text=True, timeout=8,
        )
        if info_proc.returncode != 0:
            err_txt = (info_proc.stderr or info_proc.stdout or "").lower()
            if any(hint in err_txt for hint in (
                "dockerdesktoplinuxengine",
                "cannot connect to the docker daemon",
                "is the docker daemon running",
                "error during connect",
                "pipe/",
            )):
                return None
    except (subprocess.TimeoutExpired, OSError):
        return None

    if enable_telemetry_sidecar is None:
        enable_telemetry_sidecar = os.environ.get("CSCORE_SANDBOX_TELEMETRY", "").lower() == "true"

    short_sha = _sanitize_docker_id(head_sha[:8] or "head")
    svc_clean = _sanitize_docker_id(service)
    tag = f"cscore-canary-{repo_id}-{svc_clean}:pr-{pr_number}-{short_sha}"
    container_name = f"cscore-sbx-{repo_id}-{svc_clean}-pr-{pr_number}-{short_sha}"
    net_name = f"cscore-net-{repo_id}-{svc_clean}-pr-{pr_number}-{short_sha}"
    otel_name = f"cscore-otel-{repo_id}-{svc_clean}-pr-{pr_number}-{short_sha}"
    probe_name = f"cscore-probe-{repo_id}-{svc_clean}-pr-{pr_number}-{short_sha}"
    otel_tmp_dir = None

    try:
        # Note: `docker build` retains default build networking so Dockerfile RUN steps
        # (e.g. pip/npm install) can resolve dependencies; runtime isolation is strictly
        # enforced below via `--network none` or `--internal` bridge.
        build = subprocess.run(
            ["docker", "build", "-t", tag, service_dir],
            capture_output=True, text=True, timeout=120,
        )
        if build.returncode != 0:
            return {
                "status": "execution_failed",
                "error": f"Docker build failed (exit {build.returncode}): {(build.stderr or build.stdout)[:300]}",
            }

        network_flag = "none"
        extra_env: list[str] = []
        if enable_telemetry_sidecar:
            net_res = subprocess.run(
                ["docker", "network", "create", "--driver", "bridge", "--internal", net_name],
                capture_output=True, text=True, timeout=15,
            )
            if net_res.returncode != 0:
                return {
                    "status": "execution_failed",
                    "error": f"Failed to create internal Docker network: {(net_res.stderr or net_res.stdout)[:200]}",
                }
            network_flag = net_name
            otel_tmp_dir = tempfile.mkdtemp(prefix="cscore_otel_sbx_")
            otel_cfg_path = os.path.join(otel_tmp_dir, "otel-config.yaml")
            otel_out_path = os.path.join(otel_tmp_dir, "traces.json")
            with open(otel_out_path, "w", encoding="utf-8") as f_out:
                f_out.write("")
            with open(otel_cfg_path, "w", encoding="utf-8") as f_cfg:
                f_cfg.write(
                    "receivers:\n"
                    "  otlp:\n"
                    "    protocols:\n"
                    "      grpc: {endpoint: 0.0.0.0:4317}\n"
                    "      http: {endpoint: 0.0.0.0:4318}\n"
                    "exporters:\n"
                    "  file:\n"
                    "    path: /otel-out/traces.json\n"
                    "service:\n"
                    "  pipelines:\n"
                    "    traces:\n"
                    "      receivers: [otlp]\n"
                    "      exporters: [file]\n"
                )
            otel_run = subprocess.run(
                [
                    "docker", "run", "-d", "--rm",
                    "--name", otel_name,
                    "--network", net_name,
                    "-v", f"{otel_tmp_dir}:/otel-out",
                    "otel/opentelemetry-collector-contrib:0.98.0",
                    "--config=/otel-out/otel-config.yaml",
                ],
                capture_output=True, text=True, timeout=30,
            )
            if otel_run.returncode != 0:
                return {
                    "status": "execution_failed",
                    "error": f"OTel sidecar failed to start: {(otel_run.stderr or otel_run.stdout)[:200]}",
                }
            extra_env = [
                "-e", f"OTEL_EXPORTER_OTLP_ENDPOINT=http://{otel_name}:4318",
                "-e", "OTEL_TRACES_EXPORTER=otlp",
            ]

        # Runtime isolation: --network none or --internal bridge blocks outbound internet, LAN,
        # and cloud metadata (169.254.169.254). No host ports (-P / -p) are published.
        run = subprocess.run(
            [
                "docker", "run", "-d", "--rm",
                "--name", container_name,
                "--network", network_flag,
                "--cpus", "0.5",
                "--memory", "256m",
                "--pids-limit", "64",
                "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges:true",
                "--user", "65534:65534",
                "-e", f"OTEL_SERVICE_NAME={service}",
                *extra_env,
                tag,
            ],
            capture_output=True, text=True, timeout=30,
        )
        if run.returncode != 0:
            return {
                "status": "execution_failed",
                "error": f"Docker run failed (exit {run.returncode}): {(run.stderr or run.stdout)[:300]}",
            }

        # Bounded readiness polling: distinguishes started, running, healthy/ready,
        # exited/OOM-killed, and startup timeout.
        restarts = 0
        ready = False
        failure_reason = None
        stable_running_polls = 0
        deadline = time.monotonic() + startup_timeout_s

        while time.monotonic() < deadline:
            inspect = subprocess.run(
                [
                    "docker", "inspect", container_name, "--format",
                    "{{.RestartCount}} {{.State.OOMKilled}} {{.State.Running}} "
                    "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
                ],
                capture_output=True, text=True, timeout=10,
            )
            if inspect.returncode == 0 and inspect.stdout.strip():
                parts = inspect.stdout.strip().split()
                restarts = int(parts[0]) if parts[0].isdigit() else 0
                oom_killed = len(parts) > 1 and parts[1].lower() == "true"
                running = len(parts) > 2 and parts[2].lower() == "true"
                state_status = parts[3].lower() if len(parts) > 3 else ""
                health_status = parts[4].lower() if len(parts) > 4 else "none"

                if oom_killed:
                    restarts = max(restarts, 3)
                    failure_reason = "Container was OOMKilled during startup."
                    break
                if state_status in ("exited", "dead"):
                    restarts = max(restarts, 3)
                    failure_reason = f"Container exited unexpectedly (status={state_status})."
                    break
                if health_status == "unhealthy":
                    failure_reason = "Container healthcheck reported unhealthy."
                    break

                if running:
                    if health_status == "healthy":
                        ready = True
                        break
                    if health_status == "none":
                        stable_running_polls += 1
                        if stable_running_polls >= 2:
                            ready = True
                            break
                else:
                    stable_running_polls = 0
            time.sleep(0.5)

        if failure_reason or not ready:
            err_msg = failure_reason or f"Container startup timed out after {startup_timeout_s}s."
            return {
                "status": "execution_failed",
                "evidence_source": "execution_failed",
                "error": err_msg,
                "spans": [],
                "prometheus": {},
                "docker_container_restart_count": restarts,
                "route_coverage": {"discovered": 0, "tested": 0, "failed": 0},
            }

        routes = _extract_routes(service_dir)
        if not enable_telemetry_sidecar:
            # Under --network none, host HTTP probing and OTel/Prometheus collection are disabled.
            # Report container startup/healthcheck and Docker RestartCount separately from K8s pod_restarts.
            return {
                "status": "ok",
                "evidence_source": "container_health_only",
                "spans": [],
                "prometheus": {},
                "docker_container_restart_count": restarts,
                "route_coverage": {
                    "discovered": len(routes),
                    "tested": 0,
                    "failed": 0,
                    "note": "Host HTTP route probing disabled under --network none isolation.",
                },
            }

        # Smoke-probe discovered routes from inside the isolated internal network
        tested = 0
        failed_5xx = 0
        client_4xx = 0
        conn_failed = 0
        target_port = os.environ.get("CSCORE_SANDBOX_PORT", "8080")
        probe_urls = " ".join(f"http://{container_name}:{target_port}{path}" for _, path in routes)
        probe_res = subprocess.run(
            [
                "docker", "run", "--rm",
                "--name", probe_name,
                "--network", net_name,
                "curlimages/curl:8.7.1",
                "sh", "-c",
                f"for u in {probe_urls}; do curl -s -o /dev/null -w '%{{http_code}}\\n' --max-time 3 \"$u\" || echo 000; done",
            ],
            capture_output=True, text=True, timeout=30,
        )
        for code_str in (probe_res.stdout or "").splitlines():
            code_str = code_str.strip()
            if not code_str.isdigit():
                continue
            code = int(code_str)
            if code == 0:
                conn_failed += 1
            elif code >= 500:
                tested += 1
                failed_5xx += 1
            elif 400 <= code < 500:
                tested += 1
                client_4xx += 1
            else:
                tested += 1

        stats_res = subprocess.run(
            ["docker", "stats", container_name, "--no-stream", "--format", "{{.CPUPerc}} {{.MemPerc}}"],
            capture_output=True, text=True, timeout=10,
        )
        cpu_pct, mem_pct = _parse_docker_stats(stats_res.stdout if stats_res.returncode == 0 else "")

        # Allow OTel batch flush
        time.sleep(1.0)
        otel_out_file = os.path.join(otel_tmp_dir, "traces.json") if otel_tmp_dir else ""
        raw_traces = open(otel_out_file, encoding="utf-8", errors="ignore").read() if otel_out_file and os.path.exists(otel_out_file) else ""
        resource_spans = _parse_otel_file_export(raw_traces)

        prom_metrics: dict[str, Any] = {
            "total_requests": tested,
            "http_5xx_count": failed_5xx,
            "http_4xx_count": client_4xx,
            "connection_failures": conn_failed,
            "error_rate_origin": "probe_derived" if tested > 0 else "unavailable",
            "cpu_denominator": "docker_cgroup_cpu_limit_pct",
            "mem_denominator": "docker_cgroup_mem_limit_pct",
        }
        if cpu_pct is not None:
            prom_metrics["cpu_spike_pct"] = cpu_pct
        if mem_pct is not None:
            prom_metrics["mem_spike_pct"] = mem_pct

        ev_source = "instrumented_runtime" if resource_spans else ("http_probe_only" if tested > 0 else "container_health_only")
        return {
            "status": "ok",
            "evidence_source": ev_source,
            "resourceSpans": resource_spans,
            "spans": [],
            "prometheus": prom_metrics if (tested > 0 or cpu_pct is not None) else {},
            "docker_container_restart_count": restarts,
            "route_coverage": {
                "discovered": len(routes),
                "tested": tested,
                "failed": failed_5xx,
                "connection_failures": conn_failed,
                "note": "Internal bridge network route smoke-probing with OTel sidecar.",
            },
        }
    except subprocess.TimeoutExpired as exc:
        return {"status": "execution_failed", "error": f"Docker sandbox timed out: {exc}"}
    except Exception as exc:
        return {"status": "execution_failed", "error": f"Docker sandbox error: {exc}"}
    finally:
        subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, check=False)
        if enable_telemetry_sidecar:
            subprocess.run(["docker", "rm", "-f", probe_name], capture_output=True, check=False)
            subprocess.run(["docker", "rm", "-f", otel_name], capture_output=True, check=False)
            subprocess.run(["docker", "network", "rm", net_name], capture_output=True, check=False)
            if otel_tmp_dir:
                shutil.rmtree(otel_tmp_dir, ignore_errors=True)
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True, check=False)


def run_ephemeral_pr_sandbox(
    installation_id: int,
    full_name: str,
    repo_id: int,
    pr_number: int,
    head_sha: str,
    service: str,
    downstream_services: list[str] | None = None,
) -> dict[str, Any]:
    """Execute Phase 3 Ephemeral Sandbox from GitHub PR tarball with explicit evidence separation."""
    sandbox_id = f"cscore-canary-pr-{pr_number}"
    tmp_dir = tempfile.mkdtemp(prefix=f"cscore_p3_{pr_number}_")
    add_log("phase3", f"[phase3] {service}: spinning up ephemeral sandbox {sandbox_id} from GitHub sha={head_sha[:7]}", level="info")

    try:
        try:
            service_dir = _fetch_pr_service_snapshot(installation_id, full_name, head_sha, service, tmp_dir)
        except Exception as exc:
            add_log("phase3", f"[phase3] {service}: snapshot fetch/validation failed: {exc}", level="error")
            return {
                "sandbox_id": sandbox_id,
                "status": "execution_failed",
                "evidence_source": "execution_failed",
                "evidence_complete": False,
                "features": None,
                "normalized_spans": [],
                "prometheus_metrics": {},
                "route_coverage": {"discovered": 0, "tested": 0, "failed": 0},
                "error": str(exc),
            }

        if not service_dir:
            add_log("phase3", f"[phase3] {service}: service directory not found in PR tarball (unavailable)", level="warn")
            return {
                "sandbox_id": sandbox_id,
                "status": "unavailable",
                "evidence_source": "unavailable",
                "evidence_complete": False,
                "features": None,
                "normalized_spans": [],
                "prometheus_metrics": {},
                "route_coverage": {"discovered": 0, "tested": 0, "failed": 0},
                "error": f"Service directory '{service}' not found in PR snapshot.",
            }

        docker_res = _run_docker_ephemeral_sandbox(
            service_dir, service, pr_number, repo_id=repo_id, head_sha=head_sha
        )

        if docker_res is not None and docker_res.get("status") == "execution_failed":
            # Never convert a Docker build/run failure into synthetic healthy telemetry
            add_log("phase3", f"[phase3] {service}: Docker execution failed: {docker_res.get('error')}", level="error")
            return {
                "sandbox_id": sandbox_id,
                "status": "execution_failed",
                "evidence_source": "execution_failed",
                "evidence_complete": False,
                "features": None,
                "normalized_spans": [],
                "prometheus_metrics": {},
                "docker_container_restart_count": docker_res.get("docker_container_restart_count", 0),
                "route_coverage": docker_res.get("route_coverage", {"discovered": 0, "tested": 0, "failed": 0}),
                "error": docker_res.get("error"),
            }

        local_res = None
        if docker_res is None:
            local_res = _run_local_process_sandbox(service_dir, service)

        if docker_res is not None:
            raw_telemetry = docker_res
            mapped = map_telemetry_to_phase3_features(raw_telemetry)
            evidence_source = docker_res.get("evidence_source", "container_health_only")
            route_cov = docker_res.get("route_coverage", {"discovered": 0, "tested": 0, "failed": 0})
            docker_restarts = docker_res.get("docker_container_restart_count", 0)
            process_restarts = None
        elif local_res is not None:
            raw_telemetry = local_res
            mapped = map_telemetry_to_phase3_features(raw_telemetry)
            evidence_source = "local_process_probe"
            route_cov = local_res.get("route_coverage", {"discovered": 0, "tested": 0, "failed": 0})
            docker_restarts = None
            process_restarts = local_res.get("process_restart_count", 0)
        else:
            raw_telemetry = _probe_extracted_service(service_dir, service, downstream_services or [])
            mapped = map_telemetry_to_phase3_features(raw_telemetry)
            evidence_source = "static_estimation"
            route_cov = {"discovered": len(_extract_routes(service_dir)), "tested": 0, "failed": 0}
            docker_restarts = None
            process_restarts = None

        # Compute static call-graph metadata separately (is_static_proxy=True, never fed into ML)
        static_call_graph_metadata: dict[str, Any] = {}
        try:
            from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY
            rel_paths: list[str] = []
            contents: dict[str, str] = {}
            for r_root, _, r_files in os.walk(service_dir):
                if any(skip in r_root for skip in ("node_modules", ".venv", "__pycache__", ".git")):
                    continue
                for fname in r_files:
                    fpath = os.path.join(r_root, fname)
                    rel = os.path.relpath(fpath, service_dir).replace("\\", "/")
                    rel_paths.append(rel)
                    if fname.endswith((".java", ".kt", ".js", ".ts", ".py", ".go", ".cs")) and len(contents) < 30:
                        try:
                            contents[rel] = open(fpath, encoding="utf-8", errors="ignore").read()
                        except OSError:
                            pass
            if rel_paths:
                from dataclasses import asdict
                match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(rel_paths, file_contents=contents, service_dir=service_dir)
                adapter = DEFAULT_ADAPTER_REGISTRY.get_adapter(match.adapter_id)
                static_call_graph_metadata = asdict(adapter.estimate_static_calls(contents))
                static_call_graph_metadata["adapter_id"] = adapter.adapter_id
        except Exception:
            pass

        p3_features = mapped["features"]
        evidence_complete = bool(
            mapped["evidence_complete"] and evidence_source == "instrumented_runtime"
        )
        if evidence_source == "instrumented_runtime" and evidence_complete:
            for metric_name, val in p3_features.items():
                db.add_telemetry(repo_id, service, metric_name, float(val))

        add_log(
            "phase3",
            f"[phase3] {service}: source={evidence_source} complete={evidence_complete} sandbox={sandbox_id} "
            f"depth={p3_features['max_call_depth']}, sync={p3_features['sync_call_count']}, "
            f"err={p3_features['error_rate_pct']}%, restarts={p3_features['pod_restarts']}",
            level="warn" if not evidence_complete or p3_features["pod_restarts"] > 0 or (p3_features.get("error_rate_pct") is not None and p3_features["error_rate_pct"] > 2.0) else "info",
        )

        return {
            "sandbox_id": sandbox_id,
            "status": "ok",
            "evidence_source": evidence_source,
            "evidence_complete": evidence_complete,
            "error_rate_source": mapped["error_rate_source"],
            "error_rate_complete": mapped["error_rate_complete"],
            "features": p3_features,
            "missing_features": mapped["missing_features"],
            "feature_provenance": mapped["feature_provenance"],
            "static_call_graph_metadata": static_call_graph_metadata,
            "normalized_spans": mapped["normalized_spans"],
            "trace_metadata": mapped["trace_metadata"],
            "prometheus_metrics": mapped["prometheus_metrics"],
            "docker_container_restart_count": docker_restarts,
            "process_restart_count": process_restarts,
            "route_coverage": route_cov,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
