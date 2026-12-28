"""Runs the full tri-phase analysis for one Pull Request:
Phase 1 -> Phase 2 -> Phase 3 -> Logistic Regression + Hybrid Governance -> GitHub Check."""
import inspect
import re
import time
import traceback
from typing import Optional
import uuid

import requests

from app.core import db
from app.core.provenance import RepoScanCache, make_provenance
from app.core.config import (
    CENTRAL_WORKFLOW_FILE,
    CENTRAL_WORKFLOW_REPO,
    RUNNER_PHASE3_ENABLED,
    THRESHOLD,
)
from app.github.checks import (
    build_batch_progress_summary,
    build_batch_report,
    build_report,
    classify_check_outcome,
    complete_check,
    create_check,
    find_existing_check,
    post_pr_comment,
    update_check_progress,
)
from app.services.live_logs import add_log, finish_webhook_session, set_result
from app.phases.discovery import discover_services
from app.phases.phase1 import collect_repo_history, get_phase1_features, get_pr_services
from app.phases.phase2 import evaluate_source_contract_guardrail, get_phase2_features
from app.phases.phase3 import run_ephemeral_pr_sandbox
from app.ml.scorer import predict_cscore

PHASE3_KEYS = ["max_call_depth", "sync_call_count", "cpu_spike_pct",
               "mem_spike_pct", "error_rate_pct", "pod_restarts"]
_MAX_GITHUB_ATTEMPTS = 3
_MAX_RETRY_WAIT_SECONDS = 10.0

_SENSITIVE_PATTERNS = [
    (re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._\-+/=]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"\b(?:ghp|ghs|gho|ghu|github_pat)_[A-Za-z0-9_]{8,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"-----BEGIN [A-Z ]+-----[\s\S]*?-----END [A-Z ]+-----"), "[REDACTED_KEY]"),
    (re.compile(r"[A-Za-z]:\\[^\s'\"]+"), "[REDACTED_PATH]"),
    (re.compile(r"/(?:app|tmp|home|Users|var|etc)/[^\s'\"]+"), "[REDACTED_PATH]"),
    (re.compile(r"https?://(?:127\.0\.0\.1|localhost|0\.0\.0\.0|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[0-1])\.\d+\.\d+)(?::\d+)?[^\s'\"]*"), "[REDACTED_INTERNAL_URL]"),
]


def _sanitize_github_error(raw: str, max_len: int = 220) -> str:
    """Strip credentials, tokens, local paths, and internal URLs before posting to GitHub."""
    cleaned = str(raw or "Unknown error")
    for pattern, repl in _SENSITIVE_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3] + "..."
    return cleaned


def _parse_retry_wait(headers: dict, default_wait: float) -> Optional[float]:
    """Return bounded retry delay from Retry-After / X-RateLimit-Reset, or None if wait exceeds cap."""
    lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    if "retry-after" in lowered:
        try:
            wait = float(lowered["retry-after"])
            return wait if 0.0 <= wait <= _MAX_RETRY_WAIT_SECONDS else None
        except ValueError:
            return None
    if "x-ratelimit-reset" in lowered:
        try:
            reset_ts = float(lowered["x-ratelimit-reset"])
            delta = max(0.0, reset_ts - time.time())
            return delta if delta <= _MAX_RETRY_WAIT_SECONDS else None
        except ValueError:
            return None
    return default_wait if default_wait <= _MAX_RETRY_WAIT_SECONDS else None


def _classify_http_retry(exc: Exception, attempt: int) -> tuple[bool, bool, float]:
    """Classify exception -> (should_retry, is_ambiguous_post, wait_seconds)."""
    backoff = 0.5 * (2 ** attempt)
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return (backoff <= _MAX_RETRY_WAIT_SECONDS), True, backoff

    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        resp = exc.response
        code = getattr(resp, "status_code", 0)
        headers = getattr(resp, "headers", {}) or {}
        lowered = {str(k).lower(): str(v) for k, v in headers.items()}

        if code == 429:
            wait = _parse_retry_wait(headers, backoff)
            return (wait is not None), False, (wait or 0.0)
        if code == 403:
            is_rate_limit = lowered.get("x-ratelimit-remaining") == "0" or "retry-after" in lowered
            if not is_rate_limit:
                return False, False, 0.0
            wait = _parse_retry_wait(headers, backoff)
            return (wait is not None), False, (wait or 0.0)
        if 500 <= code < 600:
            wait = _parse_retry_wait(headers, backoff)
            return (wait is not None), True, (wait or 0.0)
        return False, False, 0.0

    return False, False, 0.0


def _is_phase1_history_ineligible(p1: dict) -> bool:
    """Return True when Phase 1 evidence explicitly indicates empty, unavailable, or invalid history."""
    ev = (p1 or {}).get("evidence")
    if not isinstance(ev, dict):
        return False
    if ev.get("history_eligible") is False:
        return True
    status = ev.get("history_status")
    if status in ("unavailable", "empty", "invalid_evidence", "incomplete"):
        return True
    if status is not None and ev.get("commits_processed") == 0:
        return True
    return False


def evaluate_service_risk(
    p1: dict,
    p2: dict,
    features: dict,
    *,
    evidence_complete: bool,
    execution_failed: bool = False,
) -> dict:
    """Shared risk scoring, Phase 1/2 eligibility, guardrail, and fail-closed INCOMPLETE classification."""
    p1_ineligible = _is_phase1_history_ineligible(p1)
    p1_status = ((p1 or {}).get("evidence") or {}).get("history_status")

    if p2.get("spec_status") in ("source_inferred", "source_inferred_partial"):
        # Never feed source-derived api_changes/blast_radius into production ML scorer/scaler
        result = evaluate_source_contract_guardrail(p2, p1, features)
    elif p2.get("blast_radius", 0) > 0:
        if p1_ineligible:
            # Phase 2 hard guardrail without invoking ML on missing/empty Phase 1 history
            result = {
                "cscore": 98.0,
                "ml_cscore": None,
                "threshold": THRESHOLD,
                "decision": "HIGH_RISK",
                "ml_decision": None,
                "governance_overrides": ["phase2_blast_radius_guardrail", "incomplete_phase1_history_evidence"],
                "coupling_warning": False,
                "features": features,
            }
        else:
            try:
                result = predict_cscore(features)
            except Exception as exc:
                result = {
                    "cscore": None,
                    "ml_cscore": None,
                    "threshold": THRESHOLD,
                    "decision": "INCOMPLETE",
                    "ml_decision": None,
                    "governance_overrides": ["ml_prediction_error"],
                    "coupling_warning": False,
                    "phase3_error": f"Production model prediction error: {exc}",
                    "features": features,
                }
    elif execution_failed:
        # Never call ML scorer or emit LOW_RISK on Docker execution failure
        result = {
            "cscore": 100.0,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "decision": "HIGH_RISK",
            "ml_decision": None,
            "governance_overrides": ["phase3_execution_failed"],
            "coupling_warning": False,
            "features": features,
        }
    elif p1_ineligible:
        # Fail closed: never invoke production or candidate ML models on empty/unavailable/invalid Phase 1 history
        result = {
            "cscore": None,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "decision": "INCOMPLETE",
            "ml_decision": None,
            "governance_overrides": ["incomplete_phase1_history_evidence"],
            "coupling_warning": False,
            "features": features,
        }
    elif not evidence_complete:
        # Fail closed: never call ML scorer or emit LOW_RISK / HIGH_RISK from incomplete evidence
        result = {
            "cscore": None,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "decision": "INCOMPLETE",
            "ml_decision": None,
            "governance_overrides": ["incomplete_phase3_evidence"],
            "coupling_warning": False,
            "features": features,
        }
    else:
        try:
            result = predict_cscore(features)
        except Exception as exc:
            result = {
                "cscore": None,
                "ml_cscore": None,
                "threshold": THRESHOLD,
                "decision": "INCOMPLETE",
                "ml_decision": None,
                "governance_overrides": ["ml_prediction_error"],
                "coupling_warning": False,
                "phase3_error": f"Production model prediction error: {exc}",
                "features": features,
            }

    # Fail closed on incomplete/invalid/unverified Phase 2 contract evidence: never emit LOW_RISK
    if result["decision"] in ("LOW_RISK", "INCOMPLETE") and (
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
        overrides_list = result.setdefault("governance_overrides", [])
        if "phase2_incomplete_spec_evidence" not in overrides_list:
            overrides_list.append("phase2_incomplete_spec_evidence")

    if p1_status is not None:
        result["phase1_history_status"] = p1_status
        result["phase1_limitations"] = list(((p1 or {}).get("evidence") or {}).get("limitations") or [])
    return result


def analyze_service(
    repo,
    full_name,
    installation_id,
    pr_number,
    service,
    base_branch,
    head_sha,
    history_context=None,
    discovery=None,
    batch_id=None,
    base_sha=None,
    scan_cache: Optional[RepoScanCache] = None,
):
    p1 = get_phase1_features(
        installation_id,
        full_name,
        service,
        base_branch=base_branch,
        repo_id=repo["id"],
        history_context=history_context,
        discovery=discovery,
    ) if (history_context is not None or discovery is not None) else get_phase1_features(
        installation_id, full_name, service, base_branch=base_branch, repo_id=repo["id"]
    )
    ev = p1.get("evidence", {})
    add_log(
        "phase1",
        f"[phase1] {service}: commit_freq={p1['commit_freq']}, co_deploy_rate={p1['co_deploy_rate']}, "
        f"coupling_index={p1['coupling_index']} (history={ev.get('history_status', 'unknown')}, "
        f"discovery={ev.get('discovery_status', 'unknown')})",
        level="warn" if p1["coupling_index"] > 0.5 or not ev.get("history_complete", True) else "info",
    )

    try:
        if scan_cache is not None and "scan_cache" in inspect.signature(get_phase2_features).parameters:
            p2 = get_phase2_features(
                installation_id, full_name, service, repo["id"], base_branch, head_sha,
                base_sha=base_sha, scan_cache=scan_cache,
            )
        else:
            p2 = get_phase2_features(
                installation_id, full_name, service, repo["id"], base_branch, head_sha, base_sha=base_sha
            )
    except Exception as exc:
        # Phase 2 failure must NOT silently bypass Phase 3 execution
        p2 = {
            "api_changes": 0,
            "downstream_count": 0,
            "blast_radius": 0,
            "breaking_messages": [],
            "downstream_services": [],
            "spec_status": "comparison_error",
            "spec_deleted": False,
            "breaking_without_known_consumers": False,
            "blast_radius_evidence_complete": False,
            "limitations": [f"Phase 2 error: {exc}"],
        }
    p2_warn = (
        p2["blast_radius"] > 0
        or p2.get("breaking_without_known_consumers")
        or p2.get("spec_status") in ("invalid", "fetch_error", "comparison_error")
        or p2.get("spec_deleted")
    )
    add_log(
        "phase2",
        f"[phase2] {service}: spec_status={p2.get('spec_status')}, oasdiff breaking_changes={p2['api_changes']}, "
        f"direct_consumers={p2.get('direct_consumer_count', p2['downstream_count'])}, "
        f"transitive_consumers={p2.get('transitive_consumer_count', 0)}, blast_radius={p2['blast_radius']}",
        level="warn" if p2_warn else "info",
    )

    # Phase 3: Always execute the ephemeral PR sandbox regardless of Phase 2 breaking changes or errors.
    # Never reuse stale telemetry from previous PRs when unavailable or failed.
    canary_meta = run_ephemeral_pr_sandbox(
        installation_id=installation_id,
        full_name=full_name,
        repo_id=repo["id"],
        pr_number=pr_number,
        head_sha=head_sha,
        service=service,
        downstream_services=p2.get("downstream_services", []),
    )
    p3 = canary_meta.get("features") or {}
    phase3_status = canary_meta.get("status", "ok")
    phase3_source = canary_meta.get("evidence_source", "unavailable")
    phase3_error = canary_meta.get("error")

    features = {
        "commit_freq": p1["commit_freq"],
        "co_deploy_rate": p1["co_deploy_rate"],
        "api_changes": p2["api_changes"],
        "downstream_count": p2["downstream_count"],
    }
    for key in PHASE3_KEYS:
        features[key] = p3.get(key, 0)

    result = evaluate_service_risk(
        p1,
        p2,
        features,
        evidence_complete=bool(canary_meta and canary_meta.get("evidence_complete") is True),
        execution_failed=(phase3_status == "execution_failed"),
    )

    result["blast_radius"] = p2["blast_radius"]
    result["phase3_status"] = phase3_status
    result["phase3_evidence_source"] = phase3_source
    result["error_rate_source"] = canary_meta.get("error_rate_source", "unavailable")
    result["error_rate_complete"] = canary_meta.get("error_rate_complete", False)
    result["phase3_error"] = phase3_error
    result["docker_container_restart_count"] = canary_meta.get("docker_container_restart_count")
    result["runner_dispatched"] = False

    # Aggregate end-to-end FeatureProvenance across Phase 1, Phase 2, and Phase 3
    p1_complete = bool(ev.get("history_complete", False))
    p1_status = "complete" if p1_complete else ("unavailable" if ev.get("history_status") in ("unavailable", "empty") else "partial")
    combined_provenance = {
        "commit_freq": make_provenance(
            "commit_freq",
            p1.get("commit_freq") if p1_complete else None,
            source="git_history",
            method="30d_rolling_commit_count",
            status=p1_status,
            fallback_reason=None if p1_complete else f"Phase 1 history status: {ev.get('history_status', 'unknown')}",
        ).to_dict(),
        "co_deploy_rate": make_provenance(
            "co_deploy_rate",
            p1.get("co_deploy_rate") if p1_complete else None,
            source="git_co_change_proxy",
            method="30d_co_change_ratio",
            status=p1_status,
            is_static_proxy=True,
            fallback_reason=None if p1_complete else f"Phase 1 history status: {ev.get('history_status', 'unknown')}",
        ).to_dict(),
        "coupling_index": make_provenance(
            "coupling_index",
            (
                p1.get("ml_coupling_index")
                if p1.get("ml_coupling_index") is not None
                else round(float(p1.get("commit_freq", 0.0)) * float(p1.get("co_deploy_rate", 0.0)), 4)
            ) if p1_complete else None,
            source="git_co_change_proxy",
            method="commit_freq_x_co_deploy_rate",
            status=p1_status,
            is_static_proxy=True,
            fallback_reason=None if p1_complete else f"Phase 1 history status: {ev.get('history_status', 'unknown')}",
        ).to_dict(),
    }
    if isinstance(p2.get("feature_provenance"), dict):
        combined_provenance.update(p2["feature_provenance"])
    if isinstance(canary_meta.get("feature_provenance"), dict):
        combined_provenance.update(canary_meta["feature_provenance"])
    result["feature_provenance"] = combined_provenance

    adapter_info = ((discovery or {}).get("detected_adapters") or {}).get(service) or {}
    adapter_id = adapter_info.get("adapter_id")
    has_supported_runtime = adapter_id in (
        "java_spring", "node_js", "python_web", "go_web", "dotnet", "php_web", "ruby_web", "rust_web"
    ) or adapter_id is None  # None preserves backward compatibility when discovery wasn't passed

    already_in_batch = False
    if batch_id:
        try:
            existing_batch = db.get_runner_jobs_by_batch(batch_id)
            already_in_batch = any(j.get("service_name") == service for j in existing_batch)
        except Exception:
            already_in_batch = False

    should_dispatch = (
        RUNNER_PHASE3_ENABLED
        and phase3_status != "execution_failed"
        and not bool(canary_meta.get("evidence_complete"))
        and phase3_source in ("static_estimation", "local_process_probe", "unavailable")
        and p2["blast_radius"] == 0
        and has_supported_runtime
        and not already_in_batch
    )
    if not should_dispatch and RUNNER_PHASE3_ENABLED and not has_supported_runtime:
        result["runner_dispatch_skipped_reason"] = "no_supported_runtime_target"

    if should_dispatch:
        from app.phases.runner_phase3 import dispatch_central_runner_workflow

        job_id = f"p3-{repo['id']}-{pr_number}-{uuid.uuid4().hex[:8]}"
        db.create_runner_job(
            job_id=job_id,
            repo_id=repo["id"],
            repo_full_name=full_name,
            installation_id=installation_id,
            pr_number=pr_number,
            head_sha=head_sha,
            service_name=service,
            base_branch=base_branch,
            base_sha=base_sha,
            batch_id=batch_id,
            central_repo=CENTRAL_WORKFLOW_REPO,
            workflow_file=CENTRAL_WORKFLOW_FILE,
            status="pending",
        )
        try:
            ok_disp, disp_err = dispatch_central_runner_workflow(
                installation_id=installation_id,
                job_id=job_id,
                external_repo=full_name,
                pr_number=pr_number,
                head_sha=head_sha,
                service_name=service,
            )
        except Exception as exc:
            ok_disp, disp_err = False, _sanitize_github_error(str(exc))
        if ok_disp:
            db.update_runner_job(job_id, status="dispatched")
            result["runner_dispatched"] = True
            result["runner_job_id"] = job_id
            result["phase3_status"] = "pending_runner"
            add_log("phase3", f"[phase3] {service}: dispatched runner-native job={job_id}", level="info")
            return result, p1, p2
        db.update_runner_job(job_id, status="failed", error=disp_err)
        result["phase3_error"] = disp_err
        result.setdefault("governance_overrides", []).append("runner_dispatch_failed")

    if canary_meta and canary_meta.get("features") is not None:
        db.save_canary_run(
            repo_id=repo["id"],
            service_name=service,
            features=canary_meta["features"],
            pr_number=pr_number,
            sandbox_id=canary_meta["sandbox_id"],
            trace_spans=canary_meta["normalized_spans"],
            prometheus_metrics=canary_meta["prometheus_metrics"],
            cscore=result["cscore"],
            decision=result["decision"],
        )

    return result, p1, p2


def _safe_create_check(inst, full_name: str, head_sha: str) -> tuple[Optional[int], Optional[str]]:
    """Create a GitHub Check Run with reconciliation before retrying ambiguous POST failures."""
    last_err: Optional[str] = None
    for attempt in range(_MAX_GITHUB_ATTEMPTS):
        try:
            return create_check(inst, full_name, head_sha), None
        except Exception as exc:
            last_err = _sanitize_github_error(str(exc))
            should_retry, is_ambiguous, wait_s = _classify_http_retry(exc, attempt)

            if is_ambiguous:
                try:
                    existing_id = find_existing_check(inst, full_name, head_sha, name="C-Score")
                except Exception as rec_exc:
                    rec_err = _sanitize_github_error(str(rec_exc))
                    msg = f"[github] Check creation ambiguous and reconciliation failed ({rec_err}); aborting POST retry."
                    print(msg)
                    add_log("phase1", msg, level="error")
                    return None, f"Reconciliation failed after ambiguous create_check: {rec_err}"

                if existing_id is not None:
                    msg = f"[github] Reconciled existing active Check Run id={existing_id} for sha={head_sha[:7]}."
                    print(msg)
                    add_log("phase1", msg, level="info")
                    return existing_id, None

            if should_retry and attempt + 1 < _MAX_GITHUB_ATTEMPTS:
                if wait_s > 0:
                    time.sleep(wait_s)
                continue
            break

    msg = f"[github] Failed to create GitHub check: {last_err}"
    print(msg)
    add_log("phase1", msg, level="error")
    return None, last_err


def _safe_complete_check(
    inst,
    full_name: str,
    check_id: Optional[int],
    conclusion: str,
    title: str,
    summary: str,
    pr_number: Optional[int] = None,
    head_sha: str = "",
) -> tuple[bool, Optional[str]]:
    """Complete a GitHub Check Run with bounded retries; alert on orphaned in_progress checks."""
    if check_id is None:
        return False, "No Check Run ID available (create_check failed)."

    last_err: Optional[str] = None
    for attempt in range(_MAX_GITHUB_ATTEMPTS):
        try:
            complete_check(inst, full_name, check_id, conclusion, title, summary)
            return True, None
        except Exception as exc:
            last_err = _sanitize_github_error(str(exc))
            should_retry, _, wait_s = _classify_http_retry(exc, attempt)
            if should_retry and attempt + 1 < _MAX_GITHUB_ATTEMPTS:
                if wait_s > 0:
                    time.sleep(wait_s)
                continue
            break

    alert = (
        f"[ALERT] Orphaned in_progress Check Run: repo={full_name} pr=#{pr_number} "
        f"sha={head_sha[:7]} check_id={check_id} conclusion={conclusion} error={last_err}"
    )
    print(alert)
    add_log("phase1", alert, level="error")
    add_log("phase2", alert, level="error")
    add_log("phase3", alert, level="error")
    return False, last_err


def run_pipeline(repo: dict, pr_number: int, head_sha: str, base_branch: str, base_sha: Optional[str] = None):
    full_name, inst = repo["full_name"], repo["installation_id"]
    pipeline_msg = f"[pipeline] {full_name} PR=#{pr_number} sha={head_sha[:7]} base={base_branch}"
    print(pipeline_msg)
    add_log("phase1", pipeline_msg, level="info")
    add_log("phase2", pipeline_msg, level="info")
    add_log("phase3", pipeline_msg, level="info")

    check_id, create_err = _safe_create_check(inst, full_name, head_sha)
    engine_status = "succeeded"
    github_status = "pending" if check_id is not None else "failed"
    reporting_error: Optional[str] = create_err

    try:
        scan_cache = RepoScanCache()
        if "scan_cache" in inspect.signature(discover_services).parameters:
            discovery = discover_services(inst, full_name, ref=base_branch, repo_id=repo["id"], scan_cache=scan_cache)
        else:
            discovery = discover_services(inst, full_name, ref=base_branch, repo_id=repo["id"])
        services = get_pr_services(
            inst, full_name, pr_number, base_branch=base_branch, repo_id=repo["id"], discovery=discovery
        )
        if not services:
            add_log("phase1", "[phase1] No microservice folder changes detected in PR.", level="info")
            add_log("phase2", "[phase2] No microservice folder changes detected in PR.", level="info")
            ok, err = _safe_complete_check(
                inst, full_name, check_id, "neutral", "No service changes",
                "This PR does not change any service folder.",
                pr_number=pr_number, head_sha=head_sha,
            )
            github_status = "reported" if ok else ("in_progress_orphaned" if check_id is not None else "failed")
            reporting_error = err or reporting_error
            return

        add_log("phase1", f"[phase1] Target services in PR #{pr_number}: {', '.join(services)}", level="info")
        add_log("phase2", f"[phase2] Target services in PR #{pr_number}: {', '.join(services)}", level="info")

        # Collect repository commit history once per PR and share across all changed services
        history_context = collect_repo_history(
            installation_id=inst,
            full_name=full_name,
            base_branch=base_branch,
            repo_id=repo["id"],
            discovery=discovery,
        )

        # Analyse each changed service, report the riskiest one
        batch_id = f"batch-{repo['id']}-{pr_number}-{uuid.uuid4().hex[:8]}"
        analysed = []
        for service in services:
            result, p1, p2 = analyze_service(
                repo, full_name, inst, pr_number, service, base_branch, head_sha,
                history_context=history_context, discovery=discovery, batch_id=batch_id,
                base_sha=base_sha, scan_cache=scan_cache,
            )
            if not result.get("runner_dispatched"):
                db.save_run(repo["id"], pr_number, head_sha, service, result)
            analysed.append((service, result, p1, p2))
            verdict_msg = f"[pipeline] {service}: C-Score={result['cscore']} -> {result['decision']}"
            print(verdict_msg)
            lvl = "error" if result["decision"] in ("HIGH_RISK", "INCOMPLETE") else "success"
            add_log("phase1", verdict_msg, level=lvl)
            add_log("phase2", verdict_msg, level=lvl)

        # Priority: HIGH_RISK/failure (2) > INCOMPLETE neutral (1) > LOW_RISK success (0)
        def _service_priority(item):
            r = item[1]
            conc, _ = classify_check_outcome(r)
            if r["decision"] == "HIGH_RISK" or conc == "failure":
                tier = 2
            elif conc == "neutral":
                tier = 1
            else:
                tier = 0
            score_val = r["cscore"] if r["cscore"] is not None else -1.0
            return (tier, score_val)

        dispatched_jobs = [r["runner_job_id"] for _, r, _, _ in analysed if r.get("runner_dispatched") and r.get("runner_job_id")]
        if dispatched_jobs:
            for jid in dispatched_jobs:
                if check_id is not None:
                    db.update_runner_job(jid, check_id=check_id)
            if check_id is not None:
                try:
                    batch_jobs = db.get_runner_jobs_by_batch(batch_id)
                    update_check_progress(
                        inst,
                        full_name,
                        check_id,
                        "Preparing Runtime Environment",
                        service_name=", ".join(services),
                        dockerfile_less=True,
                        min_interval_seconds=0.0,
                        summary_override=build_batch_progress_summary(
                            batch_jobs, overall_stage="Preparing Runtime Environment", dockerfile_less=True
                        ) if len(batch_jobs) > 1 else None,
                    )
                except Exception:
                    pass
            github_status = "pending"
            return

        service, result, p1, p2 = max(analysed, key=_service_priority)
        conclusion, title = classify_check_outcome(result)
        report = (
            build_batch_report(analysed, conclusion, title)
            if len(analysed) > 1
            else build_report(service, result, p1, p2)
        )
        set_result(service, result["cscore"], result["threshold"], result["decision"], p1, p2)

        # Final PR-level verdict = the RISKIEST changed service (this is what GitHub shows)
        if len(analysed) > 1:
            summary = ", ".join(f"{s}={r['cscore']}" for s, r, _, _ in analysed)
            print(f"[pipeline] services analysed: {summary}")
            add_log("phase1", f"[pipeline] services analysed: {summary}", level="info")
            add_log("phase2", f"[pipeline] services analysed: {summary}", level="info")
        final_msg = (f"[pipeline] FINAL PR #{pr_number}: {result['decision']} "
                     f"(riskiest service: {service}, C-Score={result['cscore']}, threshold>{result['threshold']})")
        print(final_msg)
        final_lvl = "error" if result["decision"] in ("HIGH_RISK", "INCOMPLETE") else "success"
        add_log("phase1", final_msg, level=final_lvl)
        add_log("phase2", final_msg, level=final_lvl)

        ok, err = _safe_complete_check(
            inst, full_name, check_id, conclusion, title, report,
            pr_number=pr_number, head_sha=head_sha,
        )
        if result["decision"] == "HIGH_RISK":
            try:
                post_pr_comment(inst, full_name, pr_number, report)
            except Exception as exc:
                print(f"[pipeline] Failed to post PR comment: {exc}")
                add_log("phase1", f"[github] Failed to post PR comment: {_sanitize_github_error(str(exc))}", level="warn")

        github_status = "reported" if ok else ("in_progress_orphaned" if check_id is not None else "failed")
        reporting_error = err or reporting_error

    except Exception as e:  # never leave the check hanging; fail closed on engine error
        engine_status = "failed"
        traceback.print_exc()
        safe_err = _sanitize_github_error(str(e))
        add_log("phase1", f"[error] {safe_err}", level="error")
        add_log("phase2", f"[error] {safe_err}", level="error")
        ok, err = _safe_complete_check(
            inst, full_name, check_id, "failure",
            "C-Score Engine Error - Blocked (Fail-Closed)",
            f"C-Score engine encountered an internal error and failed closed: {safe_err}",
            pr_number=pr_number, head_sha=head_sha,
        )
        github_status = "reported" if ok else ("in_progress_orphaned" if check_id is not None else "failed")
        reporting_error = err or reporting_error
    finally:
        finish_webhook_session(
            engine_status=engine_status,
            github_status=github_status,
            check_id=check_id,
            reporting_error=reporting_error,
        )
