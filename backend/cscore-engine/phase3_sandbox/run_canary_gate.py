"""Phase 3 CI/CD Canary Sandbox Runner & 40.5% Gatekeeper.

Implements the 5-step Phase 3 pipeline:
  1. Ephemeral Sandbox Spin-Up (KinD / vcluster namespace) + guaranteed teardown
  2. OpenTelemetry & Prometheus Instrumentation attachment
  3. Controlled Traffic & Fault-Injection Scenarios
  4. FastAPI Telemetry Ingestion & 10-Feature Mapping (POST /v1/telemetry)
  5. Logistic Regression C-Score Calculation & 40.5% Pipeline Gate (exit 1 on > 40.5%)

Usage:
  python phase3_sandbox/run_canary_gate.py --service order-service --scenario healthy
  python phase3_sandbox/run_canary_gate.py --service order-service --scenario pod_crash --mode k8s
"""
import argparse
from datetime import datetime, timezone
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

import requests

ENGINE_DIR = Path(__file__).resolve().parent.parent
MANIFEST_PATH = Path(__file__).resolve().parent / "sandbox-manifests.yaml"
THRESHOLD = 40.5


def _run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def spin_up_k8s_sandbox(namespace: str, cluster_name: str, use_kind: bool) -> None:
    """Step 1: Spin up an isolated KinD cluster or Kubernetes namespace."""
    if use_kind and shutil.which("kind"):
        existing = _run_cmd(["kind", "get", "clusters"], check=False).stdout.splitlines()
        if cluster_name not in existing:
            print(f"[phase3][step1] Creating ephemeral KinD cluster '{cluster_name}'...")
            _run_cmd(["kind", "create", "cluster", "--name", cluster_name, "--wait", "60s"])
    if shutil.which("kubectl"):
        print(f"[phase3][step1] Creating isolated sandbox namespace '{namespace}'...")
        _run_cmd(["kubectl", "create", "namespace", namespace], check=False)
        print(f"[phase3][step2] Deploying OTel Collector & candidate service into '{namespace}'...")
        _run_cmd(["kubectl", "apply", "-n", namespace, "-f", str(MANIFEST_PATH)], check=False)
        _run_cmd(
            ["kubectl", "wait", "-n", namespace, "--for=condition=available", "deployment/otel-collector", "--timeout=60s"],
            check=False,
        )


def teardown_k8s_sandbox(namespace: str, cluster_name: str, use_kind: bool) -> None:
    """Step 1 (Teardown): Always destroy ephemeral namespace/cluster to free CI runner resources."""
    if shutil.which("kubectl"):
        print(f"[phase3][teardown] Deleting isolated namespace '{namespace}'...")
        _run_cmd(["kubectl", "delete", "namespace", namespace, "--ignore-not-found=true", "--wait=false"], check=False)
    if use_kind and shutil.which("kind"):
        print(f"[phase3][teardown] Deleting ephemeral KinD cluster '{cluster_name}'...")
        _run_cmd(["kind", "delete", "cluster", "--name", cluster_name], check=False)


def collect_k8s_pod_metrics(namespace: str) -> dict:
    """Step 3 (K8s): Query real pod restarts and CPU/Memory usage from kubectl if available."""
    restarts = 0
    if not shutil.which("kubectl"):
        return {}
    pods_out = _run_cmd(["kubectl", "get", "pods", "-n", namespace, "-o", "json"], check=False)
    if pods_out.returncode == 0 and pods_out.stdout.strip():
        try:
            data = json.loads(pods_out.stdout)
            for item in data.get("items", []):
                for cs in item.get("status", {}).get("containerStatuses", []):
                    restarts += int(cs.get("restartCount", 0))
        except json.JSONDecodeError:
            pass
    return {"pod_restarts": restarts}


def _prom_scalar(prometheus_url: str, query: str, timeout: float = 10.0) -> Optional[float]:
    """Query Prometheus /api/v1/query and return first scalar/vector float value, or None."""
    resp = requests.get(
        f"{prometheus_url.rstrip('/')}/api/v1/query",
        params={"query": query},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "success":
        return None
    results = data.get("data", {}).get("result", [])
    if not results:
        return None
    val = results[0].get("value", [None, None])[1]
    return float(val) if val is not None else None


def query_prometheus_metrics(prometheus_url: str, service_name: str, namespace: str = "") -> dict[str, Any]:
    """Query real Prometheus HTTP API for CPU, memory, 5xx error rate, and pod restarts."""
    ns_filter = f', namespace="{namespace}"' if namespace else ""
    pod_re = f"{service_name}.*"
    try:
        cpu = _prom_scalar(
            prometheus_url,
            f'avg(rate(container_cpu_usage_seconds_total{{pod=~"{pod_re}"{ns_filter}}}[2m])) * 100',
        )
        mem = _prom_scalar(
            prometheus_url,
            f'avg(container_memory_working_set_bytes{{pod=~"{pod_re}"{ns_filter}}} / '
            f'kube_pod_container_resource_limits{{resource="memory", pod=~"{pod_re}"{ns_filter}}}) * 100',
        )
        restarts = _prom_scalar(
            prometheus_url,
            f'sum(kube_pod_container_status_restarts_total{{pod=~"{pod_re}"{ns_filter}}})',
        )
        total_req = _prom_scalar(
            prometheus_url,
            f'sum(increase(http_requests_total{{service="{service_name}"}}[5m]))',
        )
        err_5xx = _prom_scalar(
            prometheus_url,
            f'sum(increase(http_requests_total{{service="{service_name}", status=~"5.."}}[5m]))',
        )
        prom: dict[str, Any] = {}
        if cpu is not None:
            prom["cpu_spike_pct"] = round(cpu, 2)
        if mem is not None:
            prom["mem_spike_pct"] = round(mem, 2)
        if restarts is not None:
            prom["pod_restarts"] = int(restarts)
        if total_req is not None:
            prom["total_requests"] = float(total_req)
            prom["http_5xx_count"] = float(err_5xx or 0.0)
        return prom
    except Exception as exc:
        return {"query_error": f"Prometheus query failed: {exc}"}


def query_trace_backend(trace_url: str, service_name: str, limit: int = 10) -> list[dict]:
    """Query Tempo (/api/search) or Jaeger (/api/traces) for recent OTLP resourceSpans."""
    base = trace_url.rstrip("/")
    try:
        # Try Jaeger API format first, then Tempo search format
        r = requests.get(
            f"{base}/api/traces",
            params={"service": service_name, "limit": limit},
            timeout=10,
        )
        if r.status_code == 200:
            body = r.json()
            if isinstance(body, dict) and isinstance(body.get("data"), list):
                spans: list[dict] = []
                for tr in body["data"]:
                    tid = tr.get("traceID", "jaeger-trace")
                    procs = tr.get("processes", {})
                    for sp in tr.get("spans", []):
                        proc_svc = procs.get(sp.get("processID", ""), {}).get("serviceName", service_name)
                        refs = sp.get("references", [])
                        parent_id = refs[0].get("spanID", "") if refs else ""
                        tags = {t.get("key"): t.get("value") for t in sp.get("tags", []) if isinstance(t, dict)}
                        is_err = bool(tags.get("error"))
                        spans.append({
                            "traceId": tid,
                            "spanId": sp.get("spanID", ""),
                            "parentSpanId": parent_id,
                            "service": proc_svc,
                            "operation": sp.get("operationName", "op"),
                            "durationMs": round(float(sp.get("duration", 0)) / 1000.0, 2),
                            "kind": str(tags.get("span.kind", "INTERNAL")).upper(),
                            "type": "SYNC_HTTP" if tags.get("http.method") else "INTERNAL",
                            "status": "ERROR" if is_err else "OK",
                        })
                return spans
    except Exception:
        pass
    return []


def run_live_canary_probe(
    probe_url: Optional[str],
    prometheus_url: Optional[str],
    trace_url: Optional[str],
    service_name: str,
    namespace: str = "",
) -> dict[str, Any]:
    """Execute live HTTP smoke traffic (if probe_url given) and query Prometheus + trace backend."""
    probe_total = 0
    probe_5xx = 0
    probe_4xx = 0
    if probe_url:
        for _ in range(5):
            try:
                resp = requests.get(probe_url, timeout=5)
                probe_total += 1
                if resp.status_code >= 500:
                    probe_5xx += 1
                elif 400 <= resp.status_code < 500:
                    probe_4xx += 1
            except Exception:
                probe_total += 1
                probe_5xx += 1
        time.sleep(2.0)

    prom = query_prometheus_metrics(prometheus_url, service_name, namespace=namespace) if prometheus_url else {}
    if probe_total > 0 and "total_requests" not in prom and not prom.get("query_error"):
        prom["total_requests"] = probe_total
        prom["http_5xx_count"] = probe_5xx
        prom["http_4xx_count"] = probe_4xx

    spans = query_trace_backend(trace_url, service_name) if trace_url else []
    return {
        "spans": spans,
        "prometheus": prom,
        "evidence_mode": "live_observability",
        "scenario_id": "live",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def run_controlled_traffic_scenario(service_name: str, scenario: str) -> dict:
    """Step 3: Execute controlled simulation scenario (explicitly labeled as non-production)."""
    print(f"[phase3][step3] Running controlled simulation scenario '{scenario}' against '{service_name}'...")

    if scenario == "healthy":
        spans = [
            {"traceId": "tr-100", "spanId": "sp-1", "parentSpanId": "", "service": "gateway", "operation": "GET /api/orders", "durationMs": 28, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-100", "spanId": "sp-2", "parentSpanId": "sp-1", "service": service_name, "operation": "GET /orders", "durationMs": 18, "type": "INTERNAL", "status": "OK"},
        ]
        prometheus = {"cpu_spike_pct": 18.5, "mem_spike_pct": 32.0, "error_rate_pct": 0.1, "pod_restarts": 0}
    elif scenario == "pod_crash":
        spans = [
            {"traceId": "tr-200", "spanId": "sp-1", "parentSpanId": "", "service": "gateway", "operation": "POST /api/orders", "durationMs": 1420, "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr-200", "spanId": "sp-2", "parentSpanId": "sp-1", "service": service_name, "operation": "POST /orders (OOMKilled)", "durationMs": 1395, "type": "INTERNAL", "status": "ERROR"},
            {"traceId": "tr-200", "spanId": "sp-3", "parentSpanId": "sp-2", "service": "book-service", "operation": "GET /books/:id", "durationMs": 1250, "type": "SYNC_HTTP", "status": "ERROR"},
        ]
        prometheus = {"cpu_spike_pct": 82.5, "mem_spike_pct": 96.4, "error_rate_pct": 8.4, "pod_restarts": 6}
    elif scenario == "deep_trace_cascade":
        # N+1 blocking cascade (deep parent-child chain + 10 sync HTTP calls)
        spans = [
            {"traceId": "tr-300", "spanId": "sp-1", "parentSpanId": "", "service": "gateway", "operation": "POST /api/checkout", "durationMs": 2200, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-2", "parentSpanId": "sp-1", "service": service_name, "operation": "CheckoutHandler", "durationMs": 2150, "type": "INTERNAL", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-3", "parentSpanId": "sp-2", "service": "inventory-service", "operation": "GET /stock/1", "durationMs": 310, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-4", "parentSpanId": "sp-3", "service": "pricing-service", "operation": "GET /price/1", "durationMs": 290, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-5", "parentSpanId": "sp-4", "service": "discount-service", "operation": "GET /discount/1", "durationMs": 240, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-6", "parentSpanId": "sp-5", "service": "tax-service", "operation": "GET /tax/calc", "durationMs": 180, "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr-300", "spanId": "sp-7", "parentSpanId": "sp-2", "service": "book-service", "operation": "GET /books/batch-1", "durationMs": 110, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-8", "parentSpanId": "sp-2", "service": "book-service", "operation": "GET /books/batch-2", "durationMs": 115, "type": "SYNC_HTTP", "status": "OK"},
            {"traceId": "tr-300", "spanId": "sp-9", "parentSpanId": "sp-2", "service": "book-service", "operation": "GET /books/batch-3", "durationMs": 120, "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr-300", "spanId": "sp-10", "parentSpanId": "sp-2", "service": "user-service", "operation": "GET /users/profile", "durationMs": 95, "type": "SYNC_HTTP", "status": "OK"},
        ]
        prometheus = {"cpu_spike_pct": 91.0, "mem_spike_pct": 84.0, "error_rate_pct": 5.2, "pod_restarts": 2}
    elif scenario == "error_spike":
        spans = [
            {"traceId": "tr-400", "spanId": "sp-1", "parentSpanId": "", "service": "gateway", "operation": "POST /api/orders", "durationMs": 450, "type": "SYNC_HTTP", "status": "ERROR"},
            {"traceId": "tr-400", "spanId": "sp-2", "parentSpanId": "sp-1", "service": service_name, "operation": "POST /orders", "durationMs": 410, "type": "INTERNAL", "status": "ERROR"},
            {"traceId": "tr-400", "spanId": "sp-3", "parentSpanId": "sp-2", "service": "payment-service", "operation": "POST /charge -> 502", "durationMs": 380, "type": "SYNC_HTTP", "status": "ERROR"},
        ]
        prometheus = {"cpu_spike_pct": 64.0, "mem_spike_pct": 71.0, "error_rate_pct": 14.5, "pod_restarts": 3}
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    return {
        "spans": spans,
        "prometheus": prometheus,
        "evidence_mode": "controlled_simulation",
        "scenario_id": scenario,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="C-Score Phase 3 Ephemeral Canary Sandbox & Gate")
    parser.add_argument("--service", default="order-service", help="Target microservice name")
    parser.add_argument("--repo", default="tharangajw/rp-core-product", help="GitHub repository full_name")
    parser.add_argument("--pr", type=int, default=99, help="Pull Request number")
    parser.add_argument(
        "--scenario",
        default="healthy",
        choices=["live", "healthy", "pod_crash", "deep_trace_cascade", "error_spike"],
        help="Live observability query ('live') or controlled simulation scenario",
    )
    parser.add_argument("--prometheus-url", default=os.environ.get("CSCORE_PROMETHEUS_URL", ""), help="Prometheus HTTP API base URL")
    parser.add_argument("--trace-url", default=os.environ.get("CSCORE_TRACE_URL", ""), help="Jaeger/Tempo HTTP API base URL")
    parser.add_argument("--live-probe-url", default="", help="Optional HTTP URL to smoke-probe before querying metrics")
    parser.add_argument("--api-key", default=os.environ.get("CSCORE_API_KEY", ""), help="Optional X-Cscore-Api-Key")
    parser.add_argument("--mode", default="local", choices=["local", "k8s"], help="Sandbox mode: local or k8s (KinD/vcluster)")
    parser.add_argument("--use-kind", action="store_true", help="Create & destroy an ephemeral KinD cluster in k8s mode")
    parser.add_argument("--engine-url", default="http://127.0.0.1:8000", help="FastAPI C-Score Engine URL")
    parser.add_argument("--in-process", action="store_true", help="Call FastAPI app in-process (for CI runners without background server)")
    parser.add_argument("--commit-freq", type=float, default=4.0, help="Phase 1 commit_freq")
    parser.add_argument("--co-deploy-rate", type=float, default=0.1, help="Phase 1 co_deploy_rate")
    parser.add_argument("--api-changes", type=float, default=0.0, help="Phase 2 api_changes")
    parser.add_argument("--downstream-count", type=float, default=0.0, help="Phase 2 downstream_count")
    args = parser.parse_args()

    sandbox_id = f"cscore-canary-pr-{args.pr}"
    cluster_name = f"cscore-sandbox-{args.pr}"

    try:
        if args.mode == "k8s":
            spin_up_k8s_sandbox(sandbox_id, cluster_name, args.use_kind)

        if args.scenario == "live":
            telemetry = run_live_canary_probe(
                probe_url=args.live_probe_url or None,
                prometheus_url=args.prometheus_url or None,
                trace_url=args.trace_url or None,
                service_name=args.service,
                namespace=sandbox_id if args.mode == "k8s" else "",
            )
        else:
            telemetry = run_controlled_traffic_scenario(args.service, args.scenario)

        if args.mode == "k8s":
            k8s_metrics = collect_k8s_pod_metrics(sandbox_id)
            if k8s_metrics.get("pod_restarts", 0) > telemetry["prometheus"].get("pod_restarts", 0):
                telemetry["prometheus"]["pod_restarts"] = k8s_metrics["pod_restarts"]

        ingest_payload = {
            "service_name": args.service,
            "repo": args.repo,
            "pr_number": args.pr,
            "sandbox_id": sandbox_id,
            "spans": telemetry["spans"],
            "prometheus": telemetry["prometheus"],
            "phase1": {
                "commit_freq": args.commit_freq,
                "co_deploy_rate": args.co_deploy_rate,
            },
            "phase2": {
                "api_changes": args.api_changes,
                "downstream_count": args.downstream_count,
            },
        }

        print(f"[phase3][step4] Sending runtime telemetry to FastAPI (/v1/telemetry) [mode={telemetry['evidence_mode']}]...")
        if args.in_process:
            sys.path.insert(0, str(ENGINE_DIR))
            from app.api.telemetry import TelemetryIngestRequest, ingest_telemetry
            from app.core import db

            db.init_db()
            verdict = ingest_telemetry(
                TelemetryIngestRequest(**ingest_payload),
                x_cscore_api_key=args.api_key or None,
            )
        else:
            headers = {"X-Cscore-Api-Key": args.api_key} if args.api_key else {}
            resp = requests.post(f"{args.engine_url}/v1/telemetry", json=ingest_payload, headers=headers, timeout=30)
            resp.raise_for_status()
            verdict = resp.json()

        cscore = verdict["cscore"]
        decision = verdict["decision"]
        gate_action = verdict["gate_action"]

        print("=" * 65)
        print(f"  PHASE 3 CANARY GATE VERDICT | Service: {args.service}")
        print("=" * 65)
        print(f"  Sandbox ID      : {sandbox_id} ({telemetry['evidence_mode']} @ {telemetry['timestamp_utc']})")
        print(f"  Phase 3 Signals : {verdict['phase3_features']}")
        score_disp = f"{cscore:.2f}%" if cscore is not None else "N/A (INCOMPLETE)"
        print(f"  XGBoost C-Score : {score_disp} (Gate Threshold: <= {THRESHOLD}%)")
        print(f"  Decision        : {decision} -> {gate_action}")
        if verdict.get("warning"):
            print(f"  WARNING         : {verdict['warning']}")
        print("=" * 65)

        if cscore is None or decision == "INCOMPLETE":
            print("[phase3][step5] INCOMPLETE EVIDENCE: failing closed.", file=sys.stderr)
            return 1

        if cscore > THRESHOLD:
            print(f"[phase3][step5] ABORTING CI/CD JOB: C-Score {cscore:.2f}% > {THRESHOLD}%", file=sys.stderr)
            return 1

        print(f"[phase3][step5] PIPELINE PASSED: C-Score {cscore:.2f}% <= {THRESHOLD}%")
        return 0

    finally:
        if args.mode == "k8s":
            teardown_k8s_sandbox(sandbox_id, cluster_name, args.use_kind)


if __name__ == "__main__":
    raise SystemExit(main())
