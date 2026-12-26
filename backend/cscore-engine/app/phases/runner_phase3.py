"""Backend orchestration, validation, and correlation for Dockerfile-less KinD Phase 3."""
import io
import json
import os
from typing import Any, Optional
import zipfile

import requests

from app.core import db
from app.core.config import (
    CENTRAL_WORKFLOW_FILE,
    CENTRAL_WORKFLOW_REF,
    CENTRAL_WORKFLOW_REPO,
    RUNNER_JOB_TIMEOUT_SECONDS,
    THRESHOLD,
)
from app.github.checks import build_report, complete_check, post_pr_comment
from app.github.client import API, get_installation_token
from app.ml.scorer import predict_cscore
from app.phases.phase1 import get_phase1_features
from app.phases.phase2 import get_phase2_features
from app.phases.phase3 import map_telemetry_to_phase3_features
from app.services.live_logs import add_log

EVIDENCE_SCHEMA_VERSION = "1.0"
MAX_ARTIFACT_BYTES = 5 * 1024 * 1024  # 5 MiB


def extract_validated_artifact_json(archive_bytes: bytes, max_bytes: int = MAX_ARTIFACT_BYTES) -> dict[str, Any]:
    """Safely extract evidence.json from a GitHub Actions zip artifact with size & path checks."""
    if not archive_bytes or len(archive_bytes) > max_bytes:
        raise ValueError(f"Artifact archive exceeds size limit ({len(archive_bytes)} > {max_bytes} bytes).")

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
        infos = zf.infolist()
        if len(infos) > 100:
            raise ValueError("Artifact archive contains too many entries.")
        total_uncompressed = 0
        for info in infos:
            norm = info.filename.replace("\\", "/")
            if norm.startswith("/") or ".." in norm.split("/"):
                raise ValueError(f"Unsafe archive path rejected: {info.filename}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink entry rejected in artifact: {info.filename}")
            total_uncompressed += info.file_size
            if total_uncompressed > max_bytes * 2:
                raise ValueError("Uncompressed artifact size exceeds safety limit.")
            if norm.endswith("evidence.json") and not info.is_dir():
                raw = zf.read(info)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("evidence.json root must be a JSON object.")
                return data
    raise ValueError("evidence.json not found in artifact archive.")


def validate_runner_evidence(evidence: dict[str, Any], pending_job: dict[str, Any]) -> tuple[bool, list[str]]:
    """Validate artifact identity, SHA, workflow run ID, schema, and pod_restarts invariants."""
    errors: list[str] = []
    if not isinstance(evidence, dict):
        return False, ["Evidence payload must be a JSON object."]

    if evidence.get("schema_version") != EVIDENCE_SCHEMA_VERSION:
        errors.append(f"Unsupported schema_version: {evidence.get('schema_version')}")

    for key in (
        "job_id", "external_repo", "pr_number", "expected_sha", "actual_sha",
        "workflow_run_id", "service_name", "build_status", "runtime_status",
        "telemetry", "field_completeness", "missing_evidence_reasons", "timestamps",
    ):
        if key not in evidence:
            errors.append(f"Missing required field: {key}")

    if evidence.get("job_id") != pending_job.get("job_id"):
        errors.append("job_id mismatch against trusted pending job.")
    if evidence.get("external_repo") != pending_job.get("repo_full_name"):
        errors.append("external_repo mismatch against trusted pending job.")
    if evidence.get("pr_number") != pending_job.get("pr_number"):
        errors.append("pr_number mismatch against trusted pending job.")
    if evidence.get("service_name") != pending_job.get("service_name"):
        errors.append("service_name mismatch against trusted pending job.")

    expected_sha = str(pending_job.get("head_sha") or "").lower()
    if str(evidence.get("expected_sha") or "").lower() != expected_sha:
        errors.append("expected_sha mismatch against trusted pending job.")
    if str(evidence.get("actual_sha") or "").lower() != expected_sha or not evidence.get("sha_verified"):
        errors.append("actual_sha does not match expected PR head SHA.")

    run_id = evidence.get("workflow_run_id")
    if not isinstance(run_id, int) or run_id <= 0:
        errors.append("workflow_run_id must be a positive integer.")
    elif pending_job.get("workflow_run_id") and run_id != pending_job["workflow_run_id"]:
        errors.append("workflow_run_id mismatch against correlated job.")

    if not evidence.get("kubernetes_available") and evidence.get("pod_restarts") is not None:
        errors.append("pod_restarts must be null when kubernetes_available is false.")

    tel = evidence.get("telemetry") or {}
    fc = evidence.get("field_completeness") or {}
    if fc.get("otel_spans") is True and not (tel.get("resourceSpans") or tel.get("spans")):
        errors.append("field_completeness.otel_spans cannot be true when spans are empty.")

    return len(errors) == 0, errors


def map_runner_evidence_to_phase3(evidence: dict[str, Any]) -> dict[str, Any]:
    """Map validated runner evidence through the existing Phase 3 feature mapper."""
    tel = evidence.get("telemetry") or {}
    probes = tel.get("http_probes") or {}
    prom: dict[str, Any] = {}
    if tel.get("cpu_spike_pct") is not None:
        prom["cpu_spike_pct"] = tel["cpu_spike_pct"]
        prom["cpu_denominator"] = "k8s_container_cpu_limit_pct"
    if tel.get("mem_spike_pct") is not None:
        prom["mem_spike_pct"] = tel["mem_spike_pct"]
        prom["mem_denominator"] = "k8s_container_mem_limit_pct"
    if probes.get("tested"):
        prom["total_requests"] = probes["tested"]
        prom["http_5xx_count"] = probes.get("http_5xx_count", 0)
        prom["http_4xx_count"] = probes.get("http_4xx_count", 0)
    if evidence.get("kubernetes_available") and evidence.get("pod_restarts") is not None:
        prom["pod_restarts"] = int(evidence["pod_restarts"])

    raw_payload = {
        "resourceSpans": tel.get("resourceSpans") or [],
        "spans": tel.get("spans") or [],
        "prometheus": prom,
    }
    return map_telemetry_to_phase3_features(raw_payload)


def _central_auth_headers(central_repo: str) -> Optional[dict[str, str]]:
    """Resolve authorization headers for the central C-Score repository (never external client token)."""
    token = os.environ.get("CSCORE_CENTRAL_WORKFLOW_TOKEN")
    if not token and central_repo:
        central_row = db.get_repo(central_repo)
        if central_row and central_row.get("installation_id"):
            token = get_installation_token(central_row["installation_id"])
    if not token:
        return None
    return {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}


def dispatch_central_runner_workflow(
    *,
    installation_id: int,
    job_id: str,
    external_repo: str,
    pr_number: int,
    head_sha: str,
    service_name: str,
    central_repo: Optional[str] = None,
    workflow_file: Optional[str] = None,
    ref: Optional[str] = None,
) -> tuple[bool, Optional[str]]:
    """Dispatch the central GitHub Actions workflow via workflow_dispatch."""
    target_repo = central_repo or CENTRAL_WORKFLOW_REPO
    target_file = workflow_file or CENTRAL_WORKFLOW_FILE
    target_ref = ref or CENTRAL_WORKFLOW_REF
    if not target_repo:
        return False, "CSCORE_CENTRAL_WORKFLOW_REPO is not configured."

    headers = _central_auth_headers(target_repo)
    if not headers:
        token = get_installation_token(installation_id)
        headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}

    url = f"{API}/repos/{target_repo}/actions/workflows/{target_file}/dispatches"
    r = requests.post(
        url,
        headers=headers,
        json={
            "ref": target_ref,
            "inputs": {
                "job_id": job_id,
                "external_repo": external_repo,
                "pr_number": str(pr_number),
                "expected_sha": head_sha,
                "service_name": service_name,
            },
        },
        timeout=20,
    )
    if r.status_code not in (201, 204):
        return False, f"workflow_dispatch failed ({r.status_code}): {r.text[:200]}"
    return True, None


def _finalize_batch_github_check(job: dict[str, Any], result: dict[str, Any], p1: dict, p2: dict):
    """Complete the PR-level GitHub Check Run once all jobs in a batch have finished."""
    if not (job.get("check_id") and job.get("installation_id")):
        return
    batch_id = job.get("batch_id")
    if batch_id:
        peers = db.get_runner_jobs_by_batch(batch_id)
        if any(p["status"] in ("pending", "dispatched") for p in peers):
            return
        # Pick highest-priority verdict across all finished batch jobs
        def _prio(p):
            rj = json.loads(p["result_json"]) if p.get("result_json") else {"decision": "INCOMPLETE", "cscore": None}
            dec = rj.get("decision", "INCOMPLETE")
            tier = 2 if dec == "HIGH_RISK" else (1 if dec == "INCOMPLETE" else 0)
            return (tier, rj.get("cscore") if rj.get("cscore") is not None else -1.0)
        winner = max(peers, key=_prio)
        win_res = json.loads(winner["result_json"]) if winner.get("result_json") else result
        svc_name = winner["service_name"]
    else:
        win_res = result
        svc_name = job["service_name"]

    report = build_report(svc_name, win_res, p1, p2)
    dec = win_res.get("decision", "INCOMPLETE")
    if dec == "HIGH_RISK":
        complete_check(job["installation_id"], job["repo_full_name"], job["check_id"], "failure", f"High Risk - C-Score {win_res.get('cscore')}", report)
        try:
            post_pr_comment(job["installation_id"], job["repo_full_name"], job["pr_number"], report)
        except Exception:
            pass
    elif dec == "INCOMPLETE":
        complete_check(job["installation_id"], job["repo_full_name"], job["check_id"], "failure", "Incomplete Risk Assessment - Blocked (Fail-Closed)", report)
    else:
        complete_check(job["installation_id"], job["repo_full_name"], job["check_id"], "success", f"Low Risk - C-Score {win_res.get('cscore')}", report)


def complete_runner_phase3_job(
    job_id: str,
    evidence: dict[str, Any],
    workflow_run_id: Optional[int] = None,
    complete_github_check: bool = True,
) -> dict[str, Any]:
    """Idempotently correlate, validate, map, and finalize a pending runner-native Phase 3 job."""
    job = db.get_runner_job(job_id)
    if not job:
        raise ValueError(f"Unknown pending runner job_id: {job_id}")

    if job.get("status") in ("completed", "failed"):
        cached = json.loads(job["result_json"]) if job.get("result_json") else {
            "job_id": job_id, "status": job["status"], "decision": "INCOMPLETE", "idempotent_replay": True
        }
        cached["idempotent_replay"] = True
        return cached

    if workflow_run_id and not job.get("workflow_run_id"):
        db.update_runner_job(job_id, workflow_run_id=workflow_run_id)
        job["workflow_run_id"] = workflow_run_id

    valid, val_errors = validate_runner_evidence(evidence, job)
    if not valid:
        err_msg = "; ".join(val_errors)
        fail_out = {"job_id": job_id, "status": "failed", "decision": "INCOMPLETE", "cscore": None, "errors": val_errors}
        db.update_runner_job(job_id, status="failed", result_json=json.dumps(fail_out), error=err_msg)
        if complete_github_check:
            _finalize_batch_github_check(
                job,
                {"decision": "INCOMPLETE", "cscore": None, "threshold": THRESHOLD, "features": {"commit_freq": 0.0, "co_deploy_rate": 0.0}, "phase3_error": err_msg},
                {"coupling_index": 0.0},
                {"blast_radius": 0, "api_changes": 0, "downstream_count": 0, "downstream_services": [], "breaking_messages": []},
            )
        return fail_out

    mapped = map_runner_evidence_to_phase3(evidence)
    p3_feats = mapped["features"]
    evidence_complete = bool(mapped["evidence_complete"])
    base_branch = job.get("base_branch") or "main"

    p1 = (
        get_phase1_features(job["installation_id"], job["repo_full_name"], job["service_name"], base_branch=base_branch, repo_id=job["repo_id"])
        if job.get("installation_id")
        else {"commit_freq": 0.0, "co_deploy_rate": 0.0, "coupling_index": 0.0}
    )
    try:
        p2 = (
            get_phase2_features(job["installation_id"], job["repo_full_name"], job["service_name"], job["repo_id"], base_branch, job["head_sha"])
            if job.get("installation_id")
            else {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []}
        )
    except Exception:
        p2 = {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []}

    full_features = {
        "commit_freq": p1.get("commit_freq", 0.0),
        "co_deploy_rate": p1.get("co_deploy_rate", 0.0),
        "api_changes": p2.get("api_changes", 0),
        "downstream_count": p2.get("downstream_count", 0),
        **p3_feats,
    }

    if p2.get("blast_radius", 0) > 0:
        result = predict_cscore(full_features)
    elif not evidence_complete:
        result = {
            "cscore": None,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "decision": "INCOMPLETE",
            "ml_decision": None,
            "governance_overrides": ["incomplete_phase3_evidence"],
            "coupling_warning": False,
            "features": full_features,
        }
    else:
        result = predict_cscore(full_features)

    result["blast_radius"] = p2.get("blast_radius", 0)
    result["phase3_status"] = evidence.get("runtime_status", "unknown")
    result["phase3_evidence_source"] = mapped["evidence_source"]
    missing = mapped["missing_features"]
    result["phase3_error"] = f"Incomplete runner evidence (missing: {', '.join(missing)})" if missing else None

    db.save_canary_run(
        repo_id=job["repo_id"],
        service_name=job["service_name"],
        features=p3_feats,
        pr_number=job["pr_number"],
        sandbox_id=f"runner-{job_id}",
        trace_spans=mapped["normalized_spans"],
        prometheus_metrics=mapped["prometheus_metrics"],
        cscore=result["cscore"],
        decision=result["decision"],
    )
    db.save_run(job["repo_id"], job["pr_number"], job["head_sha"], job["service_name"], result)

    summary_out = {
        "job_id": job_id,
        "status": "completed",
        "decision": result["decision"],
        "cscore": result["cscore"],
        "threshold": THRESHOLD,
        "features": result.get("features", full_features),
        "phase3_evidence_source": result["phase3_evidence_source"],
        "phase3_status": result["phase3_status"],
        "phase3_error": result["phase3_error"],
        "evidence_complete": evidence_complete,
        "missing_features": missing,
    }
    db.update_runner_job(
        job_id,
        status="completed",
        workflow_run_id=evidence.get("workflow_run_id"),
        result_json=json.dumps(summary_out),
    )
    add_log("phase3", f"[phase3] runner job={job_id} complete={evidence_complete} decision={result['decision']}", level="info" if evidence_complete else "warn")

    if complete_github_check:
        _finalize_batch_github_check(job, result, p1, p2)

    return summary_out


def correlate_workflow_run_completion(central_repo: str, run_id: int) -> Optional[dict[str, Any]]:
    """Correlate a completed central workflow_run via artifact name `cscore-phase3-evidence-<job_id>`."""
    headers = _central_auth_headers(central_repo)
    if not headers:
        return None
    arts_resp = requests.get(
        f"{API}/repos/{central_repo}/actions/runs/{run_id}/artifacts",
        headers=headers,
        timeout=20,
    )
    arts_resp.raise_for_status()
    artifacts = arts_resp.json().get("artifacts") or []
    for art in artifacts:
        name = art.get("name", "")
        if not name.startswith("cscore-phase3-evidence-"):
            continue
        job_id = name[len("cscore-phase3-evidence-"):]
        job = db.get_runner_job(job_id)
        if not job or (job.get("central_repo") and job["central_repo"] != central_repo):
            continue
        zip_bytes = requests.get(art["archive_download_url"], headers=headers, timeout=30).content
        evidence = extract_validated_artifact_json(zip_bytes)
        return complete_runner_phase3_job(job_id, evidence, workflow_run_id=run_id)
    return None


def expire_stale_runner_jobs(max_age_seconds: int = RUNNER_JOB_TIMEOUT_SECONDS) -> list[str]:
    """Fail closed any pending/dispatched runner jobs that exceeded timeout or were orphaned on restart."""
    expired_ids: list[str] = []
    for job in db.get_stale_runner_jobs(max_age_seconds=max_age_seconds):
        job_id = job["job_id"]
        fail_out = {"job_id": job_id, "status": "failed", "decision": "INCOMPLETE", "cscore": None, "errors": ["runner_job_timeout"]}
        db.update_runner_job(job_id, status="failed", result_json=json.dumps(fail_out), error="Runner job timed out (fail-closed INCOMPLETE).")
        _finalize_batch_github_check(
            job,
            {"decision": "INCOMPLETE", "cscore": None, "threshold": THRESHOLD, "features": {"commit_freq": 0.0, "co_deploy_rate": 0.0}, "phase3_error": "Runner job timed out (fail-closed INCOMPLETE)."},
            {"coupling_index": 0.0},
            {"blast_radius": 0, "api_changes": 0, "downstream_count": 0, "downstream_services": [], "breaking_messages": []},
        )
        expired_ids.append(job_id)
    return expired_ids
