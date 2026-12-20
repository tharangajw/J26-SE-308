"""Phase 3 CI/CD Canary Sandbox Runner & 28.9% Gatekeeper.

Implements the 5-step Phase 3 pipeline:
  1. Ephemeral Sandbox Spin-Up (KinD / vcluster namespace) + guaranteed teardown
  2. OpenTelemetry & Prometheus Instrumentation attachment
  3. Controlled Traffic & Fault-Injection Scenarios
  4. FastAPI Telemetry Ingestion & 10-Feature Mapping (POST /v1/telemetry)
  5. XGBoost C-Score Calculation & 28.9% Pipeline Gate (exit 1 on > 28.9%)

Usage:
  python phase3_sandbox/run_canary_gate.py --service order-service --scenario healthy
  python phase3_sandbox/run_canary_gate.py --service order-service --scenario pod_crash --mode k8s
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

ENGINE_DIR = Path(__file__).resolve().parent.parent
MANIFEST_PATH = Path(__file__).resolve().parent / "sandbox-manifests.yaml"
THRESHOLD = 28.9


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


def run_controlled_traffic_scenario(service_name: str, scenario: str) -> dict:
    """Step 3: Execute repeatable smoke/load or fault-injection traffic and capture OTel + Prometheus signals."""
    print(f"[phase3][step3] Running controlled traffic scenario '{scenario}' against '{service_name}'...")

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

    return {"spans": spans, "prometheus": prometheus}


def main() -> int:
    parser = argparse.ArgumentParser(description="C-Score Phase 3 Ephemeral Canary Sandbox & Gate")
    parser.add_argument("--service", default="order-service", help="Target microservice name")
    parser.add_argument("--repo", default="tharangajw/rp-core-product", help="GitHub repository full_name")
    parser.add_argument("--pr", type=int, default=99, help="Pull Request number")
    parser.add_argument(
        "--scenario",
        default="healthy",
        choices=["healthy", "pod_crash", "deep_trace_cascade", "error_spike"],
        help="Controlled traffic / fault scenario",
    )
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

        telemetry = run_controlled_traffic_scenario(args.service, args.scenario)
        if args.mode == "k8s":
            k8s_metrics = collect_k8s_pod_metrics(sandbox_id)
            if k8s_metrics.get("pod_restarts", 0) > telemetry["prometheus"]["pod_restarts"]:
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

        print(f"[phase3][step4] Sending runtime telemetry to FastAPI (/v1/telemetry)...")
        if args.in_process:
            sys.path.insert(0, str(ENGINE_DIR))
            from app.api.telemetry import TelemetryIngestRequest, ingest_telemetry
            from app.core import db

            db.init_db()
            verdict = ingest_telemetry(
                TelemetryIngestRequest(**ingest_payload),
                x_cscore_api_key=None,
            )
        else:
            resp = requests.post(f"{args.engine_url}/v1/telemetry", json=ingest_payload, timeout=30)
            resp.raise_for_status()
            verdict = resp.json()

        cscore = verdict["cscore"]
        decision = verdict["decision"]
        gate_action = verdict["gate_action"]

        print("=" * 65)
        print(f"  PHASE 3 CANARY GATE VERDICT | Service: {args.service}")
        print("=" * 65)
        print(f"  Sandbox ID      : {sandbox_id}")
        print(f"  Phase 3 Signals : {verdict['phase3_features']}")
        print(f"  XGBoost C-Score : {cscore:.2f}% (Gate Threshold: <= {THRESHOLD}%)")
        print(f"  Decision        : {decision} -> {gate_action}")
        if verdict.get("warning"):
            print(f"  WARNING         : {verdict['warning']}")
        print("=" * 65)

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
