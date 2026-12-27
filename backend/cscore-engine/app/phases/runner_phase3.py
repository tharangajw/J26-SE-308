"""Backend orchestration, validation, and correlation for Dockerfile-less KinD Phase 3."""
from datetime import datetime, timezone
import io
import json
import math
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
    compute_advisory_coupling_index,
)
from app.github.checks import (
    PROGRESS_STAGE_ORDER,
    PROGRESS_STAGES,
    build_batch_progress_summary,
    build_batch_report,
    build_report,
    classify_check_outcome,
    complete_check,
    compute_batch_overall_stage,
    post_pr_comment,
    update_check_progress,
)
from app.github.client import API, get_installation_token
from app.ml.scorer import predict_cscore
from app.phases.phase1 import get_phase1_features
from app.phases.phase2 import evaluate_source_contract_guardrail, get_phase2_features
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


def _is_valid_nonneg_num(val: Any, max_val: float = 1e7) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and 0.0 <= float(val) <= max_val


def _is_valid_iso_ts(val: Any) -> bool:
    if not isinstance(val, str) or not val.strip():
        return False
    try:
        datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _validate_resource_usage(ru: Any) -> list[str]:
    """Validate optional resource_usage artifact block without blocking missing metrics."""
    errs: list[str] = []
    if not isinstance(ru, dict):
        return ["resource_usage must be a JSON object when provided."]
    if ru.get("schema_version") not in (None, EVIDENCE_SCHEMA_VERSION):
        errs.append(f"Unsupported resource_usage.schema_version: {ru.get('schema_version')}")
    if ru.get("collection_status") not in ("complete", "partial", "unavailable"):
        errs.append("resource_usage.collection_status must be complete, partial, or unavailable.")
    dur = ru.get("observation_duration_seconds")
    if dur is not None and not _is_valid_nonneg_num(dur, max_val=3600.0):
        errs.append("resource_usage.observation_duration_seconds must be a valid non-negative number.")
    sc = ru.get("sample_count")
    if not isinstance(sc, int) or isinstance(sc, bool) or sc < 0 or sc > 500:
        errs.append("resource_usage.sample_count must be an integer between 0 and 500.")
    for ts_key in ("first_sample_timestamp", "last_sample_timestamp"):
        if ru.get(ts_key) is not None and not _is_valid_iso_ts(ru.get(ts_key)):
            errs.append(f"resource_usage.{ts_key} must be a valid ISO 8601 timestamp.")

    for kind, usage_key, limit_key, req_key in (
        ("cpu", "usage_millicores", "limit_millicores", "request_millicores"),
        ("memory", "usage_mib", "limit_mib", "request_mib"),
    ):
        block = ru.get(kind)
        if block is None:
            continue
        if not isinstance(block, dict):
            errs.append(f"resource_usage.{kind} must be a JSON object.")
            continue
        for num_key in (
            f"average_{usage_key}", f"peak_{usage_key}",
            "average_utilization_pct", "peak_utilization_pct", "minimum_utilization_pct",
            limit_key, req_key,
        ):
            val = block.get(num_key)
            if val is not None and not _is_valid_nonneg_num(val):
                errs.append(f"resource_usage.{kind}.{num_key} must be a non-negative number.")
        samples = block.get("samples", [])
        if not isinstance(samples, list) or len(samples) > 500:
            errs.append(f"resource_usage.{kind}.samples must be a list of at most 500 items.")
            continue
        for idx, item in enumerate(samples):
            if not isinstance(item, dict) or not _is_valid_iso_ts(item.get("timestamp")):
                errs.append(f"resource_usage.{kind}.samples[{idx}] must include a valid ISO 8601 timestamp.")
                break
            if not _is_valid_nonneg_num(item.get(usage_key)) or not _is_valid_nonneg_num(item.get("utilization_pct")):
                errs.append(f"resource_usage.{kind}.samples[{idx}] has invalid numeric values.")
                break
    return errs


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
    probes = tel.get("http_probes") or {}
    if fc.get("error_rate_pct") is True:
        tested_cnt = probes.get("tested")
        has_probe_cnt = isinstance(tested_cnt, (int, float)) and not isinstance(tested_cnt, bool) and tested_cnt > 0
        has_explicit_rate = tel.get("error_rate_pct") is not None
        if not has_probe_cnt and not has_explicit_rate:
            errors.append("field_completeness.error_rate_pct cannot be true without valid probe request measurements.")

    if evidence.get("resource_usage") is not None:
        errors.extend(_validate_resource_usage(evidence["resource_usage"]))

    return len(errors) == 0, errors


def map_runner_evidence_to_phase3(evidence: dict[str, Any]) -> dict[str, Any]:
    """Map validated runner evidence through the existing Phase 3 feature mapper."""
    tel = evidence.get("telemetry") or {}
    probes = tel.get("http_probes") or {}
    fc = evidence.get("field_completeness") or {}
    fc_error_rate = fc.get("error_rate_pct")
    prom: dict[str, Any] = {}
    if tel.get("cpu_spike_pct") is not None:
        prom["cpu_spike_pct"] = tel["cpu_spike_pct"]
        prom["cpu_denominator"] = "k8s_container_cpu_limit_pct"
    if tel.get("mem_spike_pct") is not None:
        prom["mem_spike_pct"] = tel["mem_spike_pct"]
        prom["mem_denominator"] = "k8s_container_mem_limit_pct"
    if fc_error_rate is not False:
        tested = probes.get("tested")
        if isinstance(tested, (int, float)) and not isinstance(tested, bool) and tested > 0:
            prom["total_requests"] = tested
            prom["http_5xx_count"] = probes.get("http_5xx_count", 0)
            prom["http_4xx_count"] = probes.get("http_4xx_count", 0)
            prom["error_rate_origin"] = probes.get("scope") or "probe_derived"
    if evidence.get("kubernetes_available") and evidence.get("pod_restarts") is not None:
        prom["pod_restarts"] = int(evidence["pod_restarts"])

    raw_payload = {
        "resourceSpans": tel.get("resourceSpans") or [],
        "spans": tel.get("spans") or [],
        "prometheus": prom,
    }
    mapped = map_telemetry_to_phase3_features(raw_payload)
    if fc_error_rate is False:
        mapped["features"]["error_rate_pct"] = None
        mapped["prometheus_metrics"]["error_rate_pct"] = None
        if "error_rate_pct" not in mapped["missing_features"]:
            mapped["missing_features"].append("error_rate_pct")
        mapped["evidence_complete"] = False
        mapped["error_rate_source"] = "unavailable"
        mapped["error_rate_complete"] = False
    return mapped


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


def _default_p1() -> dict[str, Any]:
    return {"commit_freq": 0.0, "co_deploy_rate": 0.0, "coupling_index": 0.0}


def _default_p2() -> dict[str, Any]:
    return {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []}


def _batch_priority(res: dict[str, Any]) -> tuple[int, float]:
    """Precedence: HIGH_RISK/failure (2) > INCOMPLETE neutral (1) > LOW_RISK success (0)."""
    conc, _ = classify_check_outcome(res)
    dec = res.get("decision", "INCOMPLETE")
    if dec == "HIGH_RISK" or conc == "failure":
        tier = 2
    elif conc == "neutral":
        tier = 1
    else:
        tier = 0
    score_val = res.get("cscore") if res.get("cscore") is not None else -1.0
    return (tier, float(score_val))


def _finalize_batch_github_check(job: dict[str, Any], result: dict[str, Any], p1: dict, p2: dict):
    """Complete the PR-level GitHub Check Run once all jobs in a batch have finished."""
    if not (job.get("check_id") and job.get("installation_id")):
        return
    batch_id = job.get("batch_id")
    if batch_id:
        peers = db.get_runner_jobs_by_batch(batch_id)
        if any(p["status"] in ("pending", "dispatched") for p in peers):
            return
        entries: list[tuple[str, dict, dict, dict]] = []
        for p in sorted(peers, key=lambda item: (str(item.get("service_name") or ""), int(item.get("id") or 0))):
            rj = json.loads(p["result_json"]) if p.get("result_json") else {"decision": "INCOMPLETE", "cscore": None}
            svc = rj.get("service_name") or p["service_name"]
            svc_p1 = rj.get("p1") if isinstance(rj.get("p1"), dict) else (p1 if svc == job.get("service_name") else _default_p1())
            svc_p2 = rj.get("p2") if isinstance(rj.get("p2"), dict) else (p2 if svc == job.get("service_name") else _default_p2())
            entries.append((svc, rj, svc_p1, svc_p2))

        svc_name, win_res, win_p1, win_p2 = max(entries, key=lambda item: _batch_priority(item[1]))
        conclusion, title = classify_check_outcome(win_res)
        if len(entries) > 1:
            report = build_batch_report(entries, conclusion, title)
        else:
            report = build_report(svc_name, win_res, win_p1, win_p2)
    else:
        win_res = result
        svc_name = job["service_name"]
        conclusion, title = classify_check_outcome(win_res)
        report = build_report(svc_name, win_res, p1, p2)

    complete_check(job["installation_id"], job["repo_full_name"], job["check_id"], conclusion, title, report)
    if win_res.get("decision") == "HIGH_RISK":
        try:
            post_pr_comment(job["installation_id"], job["repo_full_name"], job["pr_number"], report)
        except Exception:
            pass


def record_runner_phase3_progress(
    *,
    job_id: str,
    external_repo: str,
    pr_number: int,
    expected_sha: str,
    stage: str,
    details: Optional[str] = None,
    workflow_run_id: Optional[int] = None,
) -> dict[str, Any]:
    """Validate and atomically record monotonic per-job progress; update aggregate Check."""
    job = db.get_runner_job(job_id)
    if not job:
        raise ValueError(f"Unknown runner job_id: {job_id}")
    if external_repo != job.get("repo_full_name"):
        raise ValueError("external_repo mismatch against pending job.")
    if int(pr_number) != int(job.get("pr_number")):
        raise ValueError("pr_number mismatch against pending job.")
    if str(expected_sha or "").lower() != str(job.get("head_sha") or "").lower():
        raise ValueError("expected_sha mismatch against pending job.")
    if stage not in PROGRESS_STAGES:
        raise ValueError(f"Unsupported progress stage: {stage}")

    adv = db.advance_runner_job_progress(
        job_id,
        stage,
        PROGRESS_STAGE_ORDER,
        details=details,
        workflow_run_id=workflow_run_id,
        updated_at_iso=datetime.now(timezone.utc).isoformat(),
    )
    if not adv["accepted"]:
        return {"job_id": job_id, "accepted": False, "reason": adv["reason"]}

    updated = False
    if adv["changed"] and job.get("check_id") and job.get("installation_id"):
        peers = adv["peers"]
        overall_stage = compute_batch_overall_stage(peers)
        summary = build_batch_progress_summary(peers, overall_stage=overall_stage, dockerfile_less=True)
        try:
            updated = update_check_progress(
                job["installation_id"],
                job["repo_full_name"],
                job["check_id"],
                overall_stage,
                service_name=job.get("service_name"),
                details=details,
                dockerfile_less=True,
                summary_override=summary,
            )
        except Exception:
            updated = False

    add_log("phase3", f"[phase3] runner job={job_id} stage='{stage}' changed={adv['changed']} updated={updated}", level="info")
    return {"job_id": job_id, "accepted": True, "stage": stage, "changed": adv["changed"], "check_updated": updated}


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
        fail_out = {
            "job_id": job_id,
            "service_name": job["service_name"],
            "status": "failed",
            "decision": "INCOMPLETE",
            "cscore": None,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "validation_failed": True,
            "governance_overrides": ["runner_validation_failed"],
            "errors": val_errors,
            "phase3_error": err_msg,
            "features": {"commit_freq": 0.0, "co_deploy_rate": 0.0},
            "error_rate_source": "unavailable",
            "error_rate_complete": False,
            "p1": _default_p1(),
            "p2": _default_p2(),
        }
        claim = db.finish_runner_job_and_claim_finalization(
            job_id,
            status="failed",
            workflow_run_id=workflow_run_id,
            result_json=json.dumps(fail_out),
            error=err_msg,
        )
        if claim["already_terminal"]:
            replayed = json.loads(claim["job"]["result_json"]) if claim["job"].get("result_json") else fail_out
            replayed["idempotent_replay"] = True
            return replayed
        if complete_github_check and claim["claimed_finalization"]:
            _finalize_batch_github_check(job, fail_out, _default_p1(), _default_p2())
        elif complete_github_check and job.get("check_id") and job.get("installation_id") and claim.get("peers"):
            try:
                peers = claim["peers"]
                ov = compute_batch_overall_stage(peers)
                update_check_progress(
                    job["installation_id"], job["repo_full_name"], job["check_id"], ov,
                    dockerfile_less=True, summary_override=build_batch_progress_summary(peers, overall_stage=ov, dockerfile_less=True),
                )
            except Exception:
                pass
        return fail_out

    mapped = map_runner_evidence_to_phase3(evidence)
    p3_feats = mapped["features"]
    evidence_complete = bool(mapped["evidence_complete"])
    base_branch = job.get("base_branch") or "main"
    base_sha = job.get("base_sha")

    p1 = (
        get_phase1_features(job["installation_id"], job["repo_full_name"], job["service_name"], base_branch=base_branch, repo_id=job["repo_id"])
        if job.get("installation_id")
        else {"commit_freq": 0.0, "co_deploy_rate": 0.0, "coupling_index": 0.0}
    )
    try:
        p2 = (
            get_phase2_features(job["installation_id"], job["repo_full_name"], job["service_name"], job["repo_id"], base_branch, job["head_sha"], base_sha=base_sha)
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

    if p2.get("spec_status") in ("source_inferred", "source_inferred_partial"):
        # Never feed source-derived api_changes/blast_radius into production ML scorer/scaler
        result = evaluate_source_contract_guardrail(p2, p1, full_features)
    elif p2.get("blast_radius", 0) > 0:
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

    # Fail closed on incomplete/invalid/unverified Phase 2 contract evidence: never emit LOW_RISK
    if result["decision"] == "LOW_RISK" and (
        p2.get("spec_deleted")
        or p2.get("spec_status") in (
            "missing",
            "source_inferred",
            "source_inferred_partial",
            "invalid",
            "fetch_error",
            "comparison_error",
        )
    ):
        result["cscore"] = None
        result["ml_cscore"] = None
        result["decision"] = "INCOMPLETE"
        result.setdefault("governance_overrides", []).append("phase2_incomplete_spec_evidence")

    result["blast_radius"] = p2.get("blast_radius", 0)
    result["build_status"] = evidence.get("build_status", "unknown")
    result["phase3_status"] = evidence.get("runtime_status", "unknown")
    result["phase3_evidence_source"] = mapped["evidence_source"]
    result["error_rate_source"] = mapped.get("error_rate_source", "unavailable")
    result["error_rate_complete"] = mapped.get("error_rate_complete", False)
    if evidence.get("resource_usage") is not None:
        result["resource_usage"] = evidence["resource_usage"]
    missing = mapped["missing_features"]
    build_status = evidence.get("build_status")
    runtime_status = evidence.get("runtime_status")
    if build_status == "build_failed":
        result["phase3_error"] = "Microservice build failed in isolated runtime environment (fail-closed INCOMPLETE)."
    elif runtime_status == "startup_timeout":
        result["phase3_error"] = "Microservice startup timed out in isolated runtime environment (fail-closed INCOMPLETE)."
    elif missing:
        result["phase3_error"] = f"Incomplete runner evidence (missing: {', '.join(missing)})"
    else:
        result["phase3_error"] = None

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
        "service_name": job["service_name"],
        "status": "completed",
        "decision": result["decision"],
        "cscore": result["cscore"],
        "ml_cscore": result.get("ml_cscore"),
        "ml_decision": result.get("ml_decision"),
        "governance_overrides": result.get("governance_overrides", []),
        "threshold": THRESHOLD,
        "features": result.get("features", full_features),
        "p1": {
            "commit_freq": p1.get("commit_freq", 0.0),
            "co_deploy_rate": p1.get("co_deploy_rate", 0.0),
            "coupling_index": p1.get("coupling_index", 0.0),
        },
        "p2": {
            "api_changes": p2.get("api_changes", 0),
            "downstream_count": p2.get("downstream_count", 0),
            "blast_radius": p2.get("blast_radius", 0),
            "downstream_services": p2.get("downstream_services", []),
            "breaking_messages": p2.get("breaking_messages", []),
            "spec_status": p2.get("spec_status"),
            "confirmed_consumer_count": p2.get("confirmed_consumer_count", 0),
            "api_evidence_metadata": p2.get("api_evidence_metadata"),
            "limitations": p2.get("limitations", []),
        },
        "blast_radius": p2.get("blast_radius", 0),
        "build_status": evidence.get("build_status", "unknown"),
        "phase3_evidence_source": result["phase3_evidence_source"],
        "phase3_status": result["phase3_status"],
        "phase3_error": result["phase3_error"],
        "evidence_complete": evidence_complete,
        "error_rate_source": mapped.get("error_rate_source", "unavailable"),
        "error_rate_complete": mapped.get("error_rate_complete", False),
        "missing_features": missing,
        "resource_usage": evidence.get("resource_usage"),
    }
    claim = db.finish_runner_job_and_claim_finalization(
        job_id,
        status="completed",
        workflow_run_id=evidence.get("workflow_run_id"),
        result_json=json.dumps(summary_out),
    )
    if claim["already_terminal"]:
        replayed = json.loads(claim["job"]["result_json"]) if claim["job"].get("result_json") else summary_out
        replayed["idempotent_replay"] = True
        return replayed

    add_log("phase3", f"[phase3] runner job={job_id} complete={evidence_complete} decision={result['decision']}", level="info" if evidence_complete else "warn")

    if complete_github_check and claim["claimed_finalization"]:
        if job.get("check_id") and job.get("installation_id"):
            try:
                peers = claim.get("peers") or [job]
                update_check_progress(
                    job["installation_id"],
                    job["repo_full_name"],
                    job["check_id"],
                    "Finalizing Risk Assessment",
                    service_name=job.get("service_name"),
                    dockerfile_less=True,
                    min_interval_seconds=0.0,
                    summary_override=build_batch_progress_summary(peers, overall_stage="Finalizing Risk Assessment", dockerfile_less=True),
                )
            except Exception:
                pass
        _finalize_batch_github_check(job, result, p1, p2)
    elif complete_github_check and job.get("check_id") and job.get("installation_id") and claim.get("peers"):
        try:
            peers = claim["peers"]
            ov = compute_batch_overall_stage(peers)
            update_check_progress(
                job["installation_id"], job["repo_full_name"], job["check_id"], ov,
                dockerfile_less=True, summary_override=build_batch_progress_summary(peers, overall_stage=ov, dockerfile_less=True),
            )
        except Exception:
            pass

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
        fail_out = {
            "job_id": job_id,
            "service_name": job["service_name"],
            "status": "failed",
            "decision": "INCOMPLETE",
            "cscore": None,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "governance_overrides": ["runner_job_timeout"],
            "errors": ["runner_job_timeout"],
            "phase3_error": "Runner job timed out (fail-closed INCOMPLETE).",
            "features": {"commit_freq": 0.0, "co_deploy_rate": 0.0},
            "error_rate_source": "unavailable",
            "error_rate_complete": False,
            "p1": _default_p1(),
            "p2": _default_p2(),
        }
        claim = db.finish_runner_job_and_claim_finalization(
            job_id,
            status="failed",
            result_json=json.dumps(fail_out),
            error="Runner job timed out (fail-closed INCOMPLETE).",
        )
        if claim["claimed_finalization"]:
            _finalize_batch_github_check(job, fail_out, _default_p1(), _default_p2())
        expired_ids.append(job_id)
    return expired_ids
