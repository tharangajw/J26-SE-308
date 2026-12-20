"""Phase 3 Telemetry Ingestion & Canary Dashboard endpoints.

- POST /v1/telemetry: Ingests OpenTelemetry trace spans + Prometheus/K8s metrics
  from an ephemeral KinD/vcluster sandbox, maps them into clean numeric Phase 3
  features, combines with Phase 1 & Phase 2 features into the 10-feature vector,
  runs XGBoost C-Score inference, and returns the 28.9% pipeline gate verdict.
- GET /api/phase3/dashboard: Serves live persisted canary runs & runtime telemetry
  for the Phase 3 Runtime Topology & Infrastructure Monitor.
"""
import json
from typing import Any, Optional

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from app.core import db
from app.core.config import THRESHOLD
from app.ml.scorer import predict_cscore
from app.phases.phase3 import map_telemetry_to_phase3_features
from app.services.live_logs import add_log, get_live_logs

router = APIRouter()


class TelemetryIngestRequest(BaseModel):
    service_name: str = Field(..., description="Target microservice under canary test")
    repo: Optional[str] = Field(default=None, description="Repository full_name (e.g. owner/repo)")
    repo_id: Optional[int] = Field(default=None, description="Internal repo ID")
    pr_number: Optional[int] = Field(default=None, description="Pull request number")
    commit_sha: Optional[str] = Field(default="canary-sandbox", description="Commit SHA")
    sandbox_id: Optional[str] = Field(default="k8s-canary-ns", description="Ephemeral KinD/vcluster ID")
    spans: list[dict[str, Any]] = Field(default_factory=list, description="Flat OpenTelemetry span list")
    resourceSpans: list[dict[str, Any]] = Field(default_factory=list, description="OTLP resourceSpans")
    prometheus: dict[str, Any] = Field(default_factory=dict, description="Prometheus & K8s pod metrics")
    metrics: dict[str, Any] = Field(default_factory=dict, description="Alias for prometheus metrics")
    phase1: Optional[dict[str, float]] = Field(default=None, description="Optional Phase 1 overrides")
    phase2: Optional[dict[str, float]] = Field(default=None, description="Optional Phase 2 overrides")
    max_call_depth: Optional[int] = None
    sync_call_count: Optional[int] = None
    persist_run: bool = Field(default=True, description="Whether to record evaluation in feature_runs")


def _resolve_repo_id(req: TelemetryIngestRequest, api_key: Optional[str]) -> int:
    if api_key:
        repo = db.get_repo_by_api_key(api_key)
        if repo:
            return repo["id"]
    if req.repo_id:
        return req.repo_id
    if req.repo:
        repo = db.get_repo(req.repo)
        if repo:
            return repo["id"]
        return db.add_repo(req.repo)["id"]
    # Default to most recently active repo in DB or create a local default
    conn = db.get_conn()
    row = conn.execute("SELECT id FROM repos WHERE is_active=1 ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    if row:
        return row["id"]
    return db.add_repo("local/canary-sandbox")["id"]


def _build_developer_warning(service: str, cscore: float, features: dict, blast_radius: float) -> Optional[str]:
    if cscore <= THRESHOLD:
        return None
    reasons = []
    if blast_radius > 0:
        reasons.append(f"Breaking API Blast Radius={int(blast_radius)} (>0)")
    if features.get("pod_restarts", 0) > 0:
        reasons.append(f"Pod Restarts={int(features['pod_restarts'])}")
    if features.get("error_rate_pct", 0) > 2.0:
        reasons.append(f"Error Rate={features['error_rate_pct']}%")
    if features.get("max_call_depth", 0) > 3:
        reasons.append(f"Max Call Depth={int(features['max_call_depth'])} hops")
    if features.get("sync_call_count", 0) > 4:
        reasons.append(f"Sync Calls={int(features['sync_call_count'])} (N+1 risk)")
    detail = ", ".join(reasons) if reasons else "Combined 10-feature architectural & runtime risk"
    return (
        f"PIPELINE ABORTED: {service} scored C-Score {cscore:.2f}% (exceeds {THRESHOLD}% gate). "
        f"Triggers: {detail}."
    )


@router.post("/v1/telemetry")
@router.post("/api/phase3/ingest")
def ingest_telemetry(
    payload: TelemetryIngestRequest,
    x_cscore_api_key: Optional[str] = Header(default=None),
):
    """Ingest OTel spans + Prometheus metrics, map to 10-feature vector, and evaluate C-Score gate."""
    repo_id = _resolve_repo_id(payload, x_cscore_api_key)
    raw_dict = payload.model_dump()
    mapped = map_telemetry_to_phase3_features(raw_dict)
    p3_features = mapped["features"]

    # Persist individual Phase 3 telemetry metrics so pipeline.py can also read them
    for metric_name, val in p3_features.items():
        db.add_telemetry(repo_id, payload.service_name, metric_name, float(val))

    # Resolve Phase 1 & Phase 2 features from explicit payload, latest DB run, or defaults
    latest_p1 = {"commit_freq": 0.0, "co_deploy_rate": 0.0}
    latest_p2 = {"api_changes": 0.0, "downstream_count": 0.0}
    recent_runs = db.get_runs(repo_id=repo_id, limit=20)
    for r in recent_runs:
        if r["service_name"] == payload.service_name:
            feats = json.loads(r["features"])
            latest_p1["commit_freq"] = float(feats.get("commit_freq", 0.0) or 0.0)
            latest_p1["co_deploy_rate"] = float(feats.get("co_deploy_rate", 0.0) or 0.0)
            latest_p2["api_changes"] = float(feats.get("api_changes", 0.0) or 0.0)
            latest_p2["downstream_count"] = float(feats.get("downstream_count", 0.0) or 0.0)
            break

    if payload.phase1:
        latest_p1.update({k: float(v) for k, v in payload.phase1.items() if k in latest_p1})
    if payload.phase2:
        latest_p2.update({k: float(v) for k, v in payload.phase2.items() if k in latest_p2})

    full_vector = {
        **latest_p1,
        **latest_p2,
        **p3_features,
    }

    result = predict_cscore(full_vector)
    blast_radius = latest_p2["api_changes"] * latest_p2["downstream_count"]
    result["blast_radius"] = blast_radius

    gate_action = "ABORT" if result["cscore"] > THRESHOLD else "PROCEED"
    warning = _build_developer_warning(payload.service_name, result["cscore"], full_vector, blast_radius)

    db.save_canary_run(
        repo_id=repo_id,
        service_name=payload.service_name,
        features=p3_features,
        pr_number=payload.pr_number,
        sandbox_id=payload.sandbox_id,
        trace_spans=mapped["normalized_spans"],
        prometheus_metrics=mapped["prometheus_metrics"],
        cscore=result["cscore"],
        decision=result["decision"],
    )

    if payload.persist_run:
        db.save_run(
            repo_id=repo_id,
            pr_number=payload.pr_number or 0,
            commit_sha=payload.commit_sha or "canary-sandbox",
            service_name=payload.service_name,
            result=result,
        )

    add_log(
        "phase3",
        f"[phase3] {payload.service_name} ({payload.sandbox_id}): "
        f"depth={p3_features['max_call_depth']}, sync={p3_features['sync_call_count']}, "
        f"err={p3_features['error_rate_pct']}%, restarts={p3_features['pod_restarts']} -> "
        f"C-Score={result['cscore']}% ({gate_action})",
        level="error" if gate_action == "ABORT" else "success",
    )

    return {
        "service_name": payload.service_name,
        "sandbox_id": payload.sandbox_id,
        "cscore": result["cscore"],
        "threshold": result["threshold"],
        "decision": result["decision"],
        "gate_action": gate_action,
        "coupling_warning": result["coupling_warning"],
        "warning": warning,
        "phase3_features": p3_features,
        "features": result["features"],
        "trace_spans_count": len(mapped["normalized_spans"]),
    }


@router.get("/api/phase3/dashboard")
def get_phase3_dashboard():
    """Return live Phase 3 canary runs, aggregated runtime metrics, and 10-feature vector."""
    canary_rows = db.get_canary_runs(limit=20)
    feature_runs = db.get_runs(limit=20)

    if not canary_rows:
        return {
            "hasCanaryData": False,
            "latest": None,
            "canaryRuns": [],
            "services": [],
            "traceSpans": [],
            "summary": {
                "totalPodRestarts": 0,
                "avgCpuSpike": 0.0,
                "avgErrorRate": 0.0,
                "maxClusterDepth": 0,
                "totalSyncCalls": 0,
                "overallRuntimeStatus": "NOMINAL",
            },
            "liveLogs": get_live_logs("phase3"),
        }

    latest_row = canary_rows[0]
    latest_p3 = json.loads(latest_row["features"] or "{}")
    latest_spans = json.loads(latest_row["trace_spans"] or "[]")

    # Find matching 10-feature vector from feature_runs for the latest service
    full_features = {
        "commit_freq": 0.0,
        "co_deploy_rate": 0.0,
        "api_changes": 0.0,
        "downstream_count": 0.0,
        **latest_p3,
    }
    for fr in feature_runs:
        if fr["service_name"] == latest_row["service_name"]:
            fr_feats = json.loads(fr["features"] or "{}")
            full_features.update({
                "commit_freq": float(fr_feats.get("commit_freq", 0.0) or 0.0),
                "co_deploy_rate": float(fr_feats.get("co_deploy_rate", 0.0) or 0.0),
                "api_changes": float(fr_feats.get("api_changes", 0.0) or 0.0),
                "downstream_count": float(fr_feats.get("downstream_count", 0.0) or 0.0),
            })
            break

    c_freq = full_features["commit_freq"]
    c_deploy = full_features["co_deploy_rate"]
    coupling_idx = round(0.5 * min(c_freq / 24.0, 1.0) + 0.5 * c_deploy, 3)
    blast_radius = int(full_features["api_changes"] * full_features["downstream_count"])

    # Aggregate latest metrics per unique service across canary_rows
    seen_services: dict[str, dict] = {}
    for row in canary_rows:
        svc = row["service_name"]
        if svc in seen_services:
            continue
        p3 = json.loads(row["features"] or "{}")
        restarts = int(p3.get("pod_restarts", 0) or 0)
        err = float(p3.get("error_rate_pct", 0.0) or 0.0)
        depth = int(p3.get("max_call_depth", 0) or 0)
        sync = int(p3.get("sync_call_count", 0) or 0)
        cpu = float(p3.get("cpu_spike_pct", 0.0) or 0.0)
        mem = float(p3.get("mem_spike_pct", 0.0) or 0.0)

        if restarts > 0 or err > 5.0 or (row.get("cscore") or 0) > THRESHOLD:
            svc_status = "Critical"
        elif depth > 3 or sync > 4 or err > 2.0:
            svc_status = "Degraded"
        else:
            svc_status = "Healthy"

        seen_services[svc] = {
            "service": svc,
            "podRestarts": restarts,
            "cpuSpikePct": cpu,
            "memSpikePct": mem,
            "errorRatePct": err,
            "maxCallDepth": depth,
            "syncCallCount": sync,
            "cscore": round(float(row.get("cscore") or 0.0), 2),
            "status": svc_status,
            "sandboxId": row.get("sandbox_id") or "k8s-canary-ns",
            "evaluatedAt": row.get("created_at"),
        }

    services_list = list(seen_services.values())
    total_restarts = sum(s["podRestarts"] for s in services_list)
    avg_cpu = round(sum(s["cpuSpikePct"] for s in services_list) / len(services_list), 1)
    avg_err = round(sum(s["errorRatePct"] for s in services_list) / len(services_list), 2)
    max_depth = max(s["maxCallDepth"] for s in services_list)
    total_sync = sum(s["syncCallCount"] for s in services_list)

    latest_cscore = round(float(latest_row.get("cscore") or 0.0), 2)
    if latest_cscore > THRESHOLD or any(s["status"] == "Critical" for s in services_list):
        overall_status = "CRITICAL"
    elif any(s["status"] == "Degraded" for s in services_list):
        overall_status = "WARNING"
    else:
        overall_status = "NOMINAL"

    formatted_runs = []
    for row in canary_rows:
        p3 = json.loads(row["features"] or "{}")
        formatted_runs.append({
            "id": row["id"],
            "prNumber": row.get("pr_number"),
            "service": row["service_name"],
            "sandboxId": row.get("sandbox_id") or "k8s-canary-ns",
            "cscore": round(float(row.get("cscore") or 0.0), 2),
            "decision": row.get("decision") or "LOW_RISK",
            "features": p3,
            "createdAt": row.get("created_at"),
        })

    return {
        "hasCanaryData": True,
        "latest": {
            "service": latest_row["service_name"],
            "sandboxId": latest_row.get("sandbox_id") or "k8s-canary-ns",
            "prNumber": latest_row.get("pr_number"),
            "cscore": latest_cscore,
            "threshold": THRESHOLD,
            "decision": "ABORT" if latest_cscore > THRESHOLD else "PROCEED",
            "evaluatedAt": latest_row.get("created_at"),
            "featureVector": {
                "commitFreq": full_features["commit_freq"],
                "coDeployRate": full_features["co_deploy_rate"],
                "couplingIndex": coupling_idx,
                "apiDiff": int(full_features["api_changes"]),
                "consumers": int(full_features["downstream_count"]),
                "blastRadius": blast_radius,
                "maxCallDepth": int(latest_p3.get("max_call_depth", 0) or 0),
                "syncCallCount": int(latest_p3.get("sync_call_count", 0) or 0),
                "errorRatePct": float(latest_p3.get("error_rate_pct", 0.0) or 0.0),
                "podRestarts": int(latest_p3.get("pod_restarts", 0) or 0),
            },
        },
        "canaryRuns": formatted_runs,
        "services": services_list,
        "traceSpans": latest_spans,
        "summary": {
            "totalPodRestarts": total_restarts,
            "avgCpuSpike": avg_cpu,
            "avgErrorRate": avg_err,
            "maxClusterDepth": max_depth,
            "totalSyncCalls": total_sync,
            "overallRuntimeStatus": overall_status,
        },
        "liveLogs": get_live_logs("phase3"),
    }
