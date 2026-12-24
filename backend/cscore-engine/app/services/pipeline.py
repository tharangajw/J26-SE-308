"""Runs the full analysis for one Pull Request:
Phase 1 + Phase 2 -> XGBoost -> GitHub Check."""
import traceback

from app.core import db
from app.github.checks import build_report, complete_check, create_check, post_pr_comment
from app.services.live_logs import add_log, finish_webhook_session, set_result
from app.phases.phase1 import get_phase1_features, get_pr_services
from app.phases.phase2 import get_phase2_features
from app.phases.phase3 import run_ephemeral_pr_sandbox
from app.ml.scorer import predict_cscore

PHASE3_KEYS = ["max_call_depth", "sync_call_count", "cpu_spike_pct",
               "mem_spike_pct", "error_rate_pct", "pod_restarts"]


def analyze_service(repo, full_name, installation_id, pr_number, service, base_branch, head_sha):
    p1 = get_phase1_features(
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

    p2 = get_phase2_features(installation_id, full_name, service, repo["id"], base_branch, head_sha)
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

    # Phase 3: Only spin up ephemeral canary sandbox when Phase 2 Hard Guardrail passes.
    # Never reuse stale telemetry from previous PRs when skipped or unavailable.
    canary_meta = None
    if p2["blast_radius"] == 0:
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
    else:
        p3 = {}
        phase3_status = "skipped_due_to_phase2_guardrail"
        phase3_source = "skipped"
        phase3_error = None
        add_log(
            "phase3",
            f"[phase3] {service}: skipped (Phase 2 blast_radius={p2['blast_radius']} > 0)",
            level="info",
        )

    features = {
        "commit_freq": p1["commit_freq"],
        "co_deploy_rate": p1["co_deploy_rate"],
        "api_changes": p2["api_changes"],
        "downstream_count": p2["downstream_count"],
    }
    for key in PHASE3_KEYS:
        features[key] = p3.get(key, 0)

    if p2["blast_radius"] > 0:
        # Phase 2 Hard Guardrail triggers regardless of Phase 3
        result = predict_cscore(features)
    elif phase3_status == "execution_failed":
        # Never call ML scorer or emit LOW_RISK on Docker execution failure
        result = {
            "cscore": 100.0,
            "threshold": 28.9,
            "decision": "HIGH_RISK",
            "coupling_warning": False,
            "features": features,
        }
    elif not canary_meta or canary_meta.get("evidence_complete") is not True:
        # Fail closed: never call ML scorer or emit LOW_RISK / HIGH_RISK from incomplete evidence
        result = {
            "cscore": None,
            "threshold": 28.9,
            "decision": "INCOMPLETE",
            "coupling_warning": False,
            "features": features,
        }
    else:
        result = predict_cscore(features)

    result["blast_radius"] = p2["blast_radius"]
    result["phase3_status"] = phase3_status
    result["phase3_evidence_source"] = phase3_source
    result["phase3_error"] = phase3_error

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


def run_pipeline(repo: dict, pr_number: int, head_sha: str, base_branch: str):
    full_name, inst = repo["full_name"], repo["installation_id"]
    pipeline_msg = f"[pipeline] {full_name} PR=#{pr_number} sha={head_sha[:7]} base={base_branch}"
    print(pipeline_msg)
    add_log("phase1", pipeline_msg, level="info")
    add_log("phase2", pipeline_msg, level="info")

    check_id = create_check(inst, full_name, head_sha)

    try:
        services = get_pr_services(inst, full_name, pr_number, base_branch=base_branch, repo_id=repo["id"])
        if not services:
            add_log("phase1", "[phase1] No microservice folder changes detected in PR.", level="info")
            add_log("phase2", "[phase2] No microservice folder changes detected in PR.", level="info")
            complete_check(inst, full_name, check_id, "neutral", "No service changes",
                           "This PR does not change any service folder.")
            finish_webhook_session()
            return

        add_log("phase1", f"[phase1] Target services in PR #{pr_number}: {', '.join(services)}", level="info")
        add_log("phase2", f"[phase2] Target services in PR #{pr_number}: {', '.join(services)}", level="info")

        # Analyse each changed service, report the riskiest one
        analysed = []
        for service in services:
            result, p1, p2 = analyze_service(repo, full_name, inst, pr_number, service, base_branch, head_sha)
            db.save_run(repo["id"], pr_number, head_sha, service, result)
            analysed.append((service, result, p1, p2))
            verdict_msg = f"[pipeline] {service}: C-Score={result['cscore']} -> {result['decision']}"
            print(verdict_msg)
            lvl = "error" if result["decision"] == "HIGH_RISK" else "success"
            add_log("phase1", verdict_msg, level=lvl)
            add_log("phase2", verdict_msg, level=lvl)

        # Priority: HIGH_RISK > INCOMPLETE > LOW_RISK (never let incomplete become LOW_RISK)
        def _service_priority(item):
            r = item[1]
            tier = 2 if r["decision"] == "HIGH_RISK" else (1 if r["decision"] == "INCOMPLETE" else 0)
            score_val = r["cscore"] if r["cscore"] is not None else -1.0
            return (tier, score_val)

        service, result, p1, p2 = max(analysed, key=_service_priority)
        report = build_report(service, result, p1, p2)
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
        final_lvl = "error" if result["decision"] == "HIGH_RISK" else "success"
        add_log("phase1", final_msg, level=final_lvl)
        add_log("phase2", final_msg, level=final_lvl)

        if result["decision"] == "HIGH_RISK":
            complete_check(inst, full_name, check_id, "failure",
                           f"High Risk - C-Score {result['cscore']}", report)
            post_pr_comment(inst, full_name, pr_number, report)
        elif result["decision"] == "INCOMPLETE":
            complete_check(inst, full_name, check_id, "neutral",
                           "Incomplete Risk Assessment (Phase 3 Evidence Unavailable)", report)
        else:
            complete_check(inst, full_name, check_id, "success",
                           f"Low Risk - C-Score {result['cscore']}", report)

    except Exception as e:  # never leave the check hanging
        traceback.print_exc()
        add_log("phase1", f"[error] {str(e)}", level="error")
        add_log("phase2", f"[error] {str(e)}", level="error")
        complete_check(inst, full_name, check_id, "neutral", "C-Score engine error", str(e))
    finally:
        finish_webhook_session()
