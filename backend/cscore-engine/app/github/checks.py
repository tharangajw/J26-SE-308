"""GitHub Checks API (green/red check) and PR comments."""
import json
import time
from typing import Optional
import requests

from app.github.client import API, get_installation_token

PROGRESS_STAGES = (
    "Architectural Analysis",
    "Preparing Runtime Environment",
    "Building Microservices",
    "Deploying Microservices",
    "Collecting Runtime Telemetry",
    "Finalizing Risk Assessment",
)
PROGRESS_STAGE_ORDER = {stage: idx for idx, stage in enumerate(PROGRESS_STAGES)}

INITIAL_WAITING_SUMMARY = (
    "Your PR is undergoing architectural and runtime risk analysis. "
    "Runtime verification may take several minutes because the system needs to prepare an isolated environment, "
    "build and start the affected microservice, and collect runtime telemetry. "
    "No client-side Dockerfile is required. Please wait for the final C-Score report."
)

DOCKERFILE_LESS_EXPLANATION = (
    "Your repository does not need a Dockerfile. C-Score is preparing an isolated runtime environment "
    "and automatically building the detected service technology. This preparation can take several minutes."
)

_last_progress_cache: dict[int, tuple[str, float]] = {}


def build_progress_summary(
    current_stage: str,
    *,
    service_name: Optional[str] = None,
    details: Optional[str] = None,
    dockerfile_less: bool = False,
) -> str:
    """Build an in-progress Check Run summary with real stage status (no fabricated percentages)."""
    lines = [
        "## C-Score Runtime Analysis in Progress",
        "",
        INITIAL_WAITING_SUMMARY,
    ]
    if dockerfile_less:
        lines += ["", f"> {DOCKERFILE_LESS_EXPLANATION}"]
    if service_name:
        lines += ["", f"**Target Service:** `{service_name}`"]
    lines += ["", "### Analysis Stages"]
    cur_idx = PROGRESS_STAGES.index(current_stage) if current_stage in PROGRESS_STAGES else 0
    for idx, stage in enumerate(PROGRESS_STAGES):
        if idx < cur_idx:
            marker = "✅"
        elif idx == cur_idx:
            marker = "⏳"
        else:
            marker = "⬜"
        lines.append(f"- {marker} {stage}")
    if details:
        lines += ["", f"**Current Activity:** {details}"]
    return "\n".join(lines)


def _extract_job_stage(job: dict) -> str:
    status = job.get("status")
    if status == "completed":
        return "Completed"
    if status == "failed":
        return "Incomplete / Failed"
    if job.get("result_json"):
        try:
            data = json.loads(job["result_json"])
            prog = data.get("_progress") if isinstance(data, dict) else None
            if isinstance(prog, dict) and prog.get("stage") in PROGRESS_STAGE_ORDER:
                return prog["stage"]
        except (ValueError, TypeError):
            pass
    return "Preparing Runtime Environment" if status == "dispatched" else PROGRESS_STAGES[0]


def compute_batch_overall_stage(jobs: list[dict]) -> str:
    """Return the least-advanced active job stage, or Finalizing Risk Assessment if all terminal."""
    active_indices = [
        PROGRESS_STAGE_ORDER[_extract_job_stage(j)]
        for j in jobs
        if j.get("status") in ("pending", "dispatched") and _extract_job_stage(j) in PROGRESS_STAGE_ORDER
    ]
    if not active_indices:
        return "Finalizing Risk Assessment"
    return PROGRESS_STAGES[min(active_indices)]


def build_batch_progress_summary(
    jobs: list[dict],
    *,
    overall_stage: Optional[str] = None,
    dockerfile_less: bool = True,
) -> str:
    """Build deterministic aggregate GitHub Check progress summary across sibling batch jobs."""
    sorted_jobs = sorted(jobs, key=lambda j: (str(j.get("service_name") or ""), str(j.get("job_id") or "")))
    stage = overall_stage or compute_batch_overall_stage(sorted_jobs)
    if len(sorted_jobs) <= 1:
        svc = sorted_jobs[0].get("service_name") if sorted_jobs else None
        return build_progress_summary(stage, service_name=svc, dockerfile_less=dockerfile_less)

    lines = [
        "## C-Score Runtime Analysis in Progress",
        "",
        INITIAL_WAITING_SUMMARY,
    ]
    if dockerfile_less:
        lines += ["", f"> {DOCKERFILE_LESS_EXPLANATION}"]
    lines += [
        "",
        "### Runtime Analysis Progress",
        "",
    ]
    for job in sorted_jobs:
        lines.append(f"- `{job.get('service_name', 'unknown')}` — {_extract_job_stage(job)}")
    lines += [
        "",
        f"**Overall status:** `Runtime analysis in progress — {len(sorted_jobs)} services` (Current stage: {stage})",
    ]
    return "\n".join(lines)


def _headers(installation_id):
    token = get_installation_token(installation_id)
    return {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}


def find_existing_check(
    installation_id,
    full_name: str,
    head_sha: str,
    name: str = "C-Score",
    max_pages: int = 5,
) -> Optional[int]:
    """Reconcile active ('queued' or 'in_progress') Check Runs for exact repo, head_sha, and name.

    Ignores stale 'completed' Check Runs and paginates safely.
    """
    headers = _headers(installation_id)
    for page in range(1, max_pages + 1):
        r = requests.get(
            f"{API}/repos/{full_name}/commits/{head_sha}/check-runs",
            headers=headers,
            params={"check_name": name, "per_page": 100, "page": page},
            timeout=20,
        )
        r.raise_for_status()
        data = r.json() if isinstance(r.json(), dict) else {}
        runs = data.get("check_runs") or []
        if not runs:
            break
        # Prefer newest active run matching exact name and head_sha
        for run in sorted(runs, key=lambda x: int(x.get("id", 0)), reverse=True):
            if (
                run.get("name") == name
                and run.get("head_sha") in (head_sha, None)
                and run.get("status") in ("queued", "in_progress")
            ):
                return int(run["id"])
        if len(runs) < 100:
            break
    return None


def create_check(installation_id, full_name, head_sha):
    """Show an 'in progress' check with the initial waiting notice on the PR. Returns the check id."""
    r = requests.post(
        f"{API}/repos/{full_name}/check-runs",
        headers=_headers(installation_id),
        json={
            "name": "C-Score",
            "head_sha": head_sha,
            "status": "in_progress",
            "output": {
                "title": "C-Score Runtime Analysis in Progress",
                "summary": build_progress_summary(PROGRESS_STAGES[0]),
            },
        },
        timeout=30,
    )
    r.raise_for_status()
    check_id = r.json()["id"]
    _last_progress_cache[int(check_id)] = (PROGRESS_STAGES[0], f"{PROGRESS_STAGES[0]}:::False:", time.monotonic())
    return check_id


def update_check_progress(
    installation_id,
    full_name: str,
    check_id: int,
    stage: str,
    *,
    service_name: Optional[str] = None,
    details: Optional[str] = None,
    dockerfile_less: bool = False,
    min_interval_seconds: float = 5.0,
    summary_override: Optional[str] = None,
) -> bool:
    """Update an in-progress Check Run monotonically; never regresses to an earlier stage."""
    cid = int(check_id)
    new_idx = PROGRESS_STAGE_ORDER.get(stage, -1)
    if new_idx < 0:
        return False
    cache_key = f"{stage}:{service_name or ''}:{details or ''}:{dockerfile_less}:{summary_override or ''}"
    now = time.monotonic()
    prev = _last_progress_cache.get(cid)
    if prev is not None:
        prev_stage, prev_key, prev_ts = prev
        prev_idx = PROGRESS_STAGE_ORDER.get(prev_stage, -1)
        if new_idx < prev_idx:
            return False
        if prev_key == cache_key:
            return False
        if new_idx == prev_idx and (now - prev_ts) < min_interval_seconds and summary_override is None:
            return False

    summary = summary_override or build_progress_summary(
        stage,
        service_name=service_name,
        details=details,
        dockerfile_less=dockerfile_less,
    )
    r = requests.patch(
        f"{API}/repos/{full_name}/check-runs/{cid}",
        headers=_headers(installation_id),
        json={
            "status": "in_progress",
            "output": {
                "title": f"C-Score Runtime Analysis in Progress — {stage}",
                "summary": summary,
            },
        },
        timeout=20,
    )
    r.raise_for_status()
    _last_progress_cache[cid] = (stage, cache_key, now)
    return True


def complete_check(installation_id, full_name, check_id, conclusion, title, summary):
    """conclusion: 'success' (green) | 'failure' (red) | 'neutral'."""
    if check_id is not None:
        _last_progress_cache.pop(int(check_id), None)
    r = requests.patch(
        f"{API}/repos/{full_name}/check-runs/{check_id}",
        headers=_headers(installation_id),
        json={
            "status": "completed",
            "conclusion": conclusion,
            "output": {"title": title, "summary": summary},
        },
        timeout=30,
    )
    r.raise_for_status()


def post_pr_comment(installation_id, full_name, pr_number, body):
    r = requests.post(
        f"{API}/repos/{full_name}/issues/{pr_number}/comments",
        headers=_headers(installation_id),
        json={"body": body},
        timeout=30,
    )
    r.raise_for_status()


def _fmt_val(val, suffix="", precision=2):
    if val is None:
        return "Unavailable"
    if isinstance(val, float):
        return f"{round(val, precision)}{suffix}"
    return f"{val}{suffix}"


def _sample_timeline_rows(cpu_samples: list, mem_samples: list, limit: int = 8) -> tuple[list[str], bool]:
    mem_by_ts = {s.get("timestamp"): s for s in mem_samples if isinstance(s, dict) and s.get("timestamp")}
    cpu_by_ts = {s.get("timestamp"): s for s in cpu_samples if isinstance(s, dict) and s.get("timestamp")}
    ordered_ts = [s.get("timestamp") for s in cpu_samples if isinstance(s, dict) and s.get("timestamp")]
    for s in mem_samples:
        ts = s.get("timestamp") if isinstance(s, dict) else None
        if ts and ts not in cpu_by_ts:
            ordered_ts.append(ts)
    if not ordered_ts:
        return [], False
    truncated = len(ordered_ts) > limit
    if truncated:
        step = (len(ordered_ts) - 1) / (limit - 1)
        indices = sorted({round(i * step) for i in range(limit)})
        selected = [ordered_ts[i] for i in indices]
    else:
        selected = ordered_ts
    rows = []
    for ts in selected:
        cs = cpu_by_ts.get(ts)
        ms = mem_by_ts.get(ts)
        cpu_str = f"{_fmt_val(cs.get('utilization_pct'), '%')} ({_fmt_val(cs.get('usage_millicores'), 'm')})" if cs else "Unavailable"
        mem_str = f"{_fmt_val(ms.get('utilization_pct'), '%')} ({_fmt_val(ms.get('usage_mib'), ' MiB')})" if ms else "Unavailable"
        rows.append(f"| `{ts}` | {cpu_str} | {mem_str} |")
    return rows, truncated


def _format_resource_analysis(resource_usage: dict | None) -> list[str]:
    lines = ["", "### Runtime Resource Analysis (Informational Only)"]
    if not isinstance(resource_usage, dict):
        lines += [
            "",
            "- **Status:** Unavailable",
            "- **CPU:** Unavailable",
            "- **Memory:** Unavailable",
        ]
        return lines

    cpu = resource_usage.get("cpu") or {}
    mem = resource_usage.get("memory") or {}
    status = str(resource_usage.get("collection_status") or "unavailable").capitalize()
    duration = _fmt_val(resource_usage.get("observation_duration_seconds"), " seconds")
    source = resource_usage.get("source") or "Unavailable"
    sample_count = resource_usage.get("sample_count")
    first_ts = resource_usage.get("first_sample_timestamp") or "Unavailable"
    last_ts = resource_usage.get("last_sample_timestamp") or "Unavailable"

    lines += [
        "",
        "**CPU:**",
        f"- Average: {_fmt_val(cpu.get('average_utilization_pct'), '%')}",
        f"- Peak: {_fmt_val(cpu.get('peak_utilization_pct'), '%')}",
        f"- Minimum: {_fmt_val(cpu.get('minimum_utilization_pct'), '%')}",
        f"- Average Consumption: {_fmt_val(cpu.get('average_usage_millicores'), 'm')}",
        f"- Peak Consumption: {_fmt_val(cpu.get('peak_usage_millicores'), 'm')}",
        f"- Request / Limit: {_fmt_val(cpu.get('request_millicores'), 'm')} / {_fmt_val(cpu.get('limit_millicores'), 'm')}",
        f"- Samples: {cpu.get('sample_count') if cpu.get('sample_count') is not None else 'Unavailable'}",
        "",
        "**Memory:**",
        f"- Average: {_fmt_val(mem.get('average_usage_mib'), ' MiB')} ({_fmt_val(mem.get('average_utilization_pct'), '%')})",
        f"- Peak: {_fmt_val(mem.get('peak_usage_mib'), ' MiB')} ({_fmt_val(mem.get('peak_utilization_pct'), '%')})",
        f"- Minimum: {_fmt_val(mem.get('minimum_utilization_pct'), '%')}",
        f"- Request / Limit: {_fmt_val(mem.get('request_mib'), ' MiB')} / {_fmt_val(mem.get('limit_mib'), ' MiB')}",
        f"- Samples: {mem.get('sample_count') if mem.get('sample_count') is not None else 'Unavailable'}",
        "",
        "**Observation:**",
        f"- Duration: {duration}",
        f"- Samples: {sample_count if sample_count is not None else 'Unavailable'}",
        f"- Source: {source}",
        f"- Status: {status}",
        f"- First Sample: `{first_ts}`" if first_ts != "Unavailable" else "- First Sample: Unavailable",
        f"- Last Sample: `{last_ts}`" if last_ts != "Unavailable" else "- Last Sample: Unavailable",
    ]

    timeline_rows, truncated = _sample_timeline_rows(cpu.get("samples") or [], mem.get("samples") or [])
    if timeline_rows:
        lines += [
            "",
            "**Usage Timeline:**" + (f" *(showing {len(timeline_rows)} representative samples of {sample_count})*" if truncated else ""),
            "| Timestamp (UTC) | CPU | Memory |",
            "|---|---|---|",
            *timeline_rows,
        ]
    else:
        lines += ["", "**Usage Timeline:** Unavailable"]
    return lines


def classify_check_outcome(result: dict) -> tuple[str, str]:
    """Map an assessment result to (github_conclusion, check_title) without hiding failures."""
    dec = result.get("decision", "INCOMPLETE")
    overrides = set(result.get("governance_overrides") or [])
    errors = set(result.get("errors") or [])
    err_text = str(result.get("phase3_error") or "").lower()
    build_status = str(result.get("build_status") or "").lower()
    p3_status = str(result.get("phase3_status") or "").lower()

    if dec == "HIGH_RISK":
        if "phase3_execution_failed" in overrides:
            return "failure", "High Risk - Phase 3 Execution Failed"
        if "phase2_source_contract_break_guardrail" in overrides:
            return "failure", "High Risk - Source Contract Break Guardrail"
        return "failure", f"High Risk - C-Score {result.get('cscore')}"

    if dec == "LOW_RISK":
        return "success", f"Low Risk - C-Score {result.get('cscore')}"

    # Security / integrity / artifact validation failures must always block
    if (
        result.get("validation_failed")
        or result.get("integrity_failure")
        or "runner_validation_failed" in overrides
        or "sha_mismatch" in err_text
    ):
        return "failure", "C-Score Validation Failed - Blocked (Integrity/Security)"

    # Technical execution, dispatch, build, startup, and timeout failures block by default
    if (
        "runner_job_timeout" in overrides
        or "runner_job_timeout" in errors
        or "runner_dispatch_failed" in overrides
        or "phase3_execution_failed" in overrides
        or build_status == "build_failed"
        or p3_status == "startup_timeout"
        or "build failed" in err_text
        or "timed out" in err_text
    ):
        return "failure", "C-Score Technical Execution Failure - Blocked"

    # Explicitly classified missing-evidence INCOMPLETE is non-blocking (neutral warning)
    if (
        "incomplete_phase1_history_evidence" in overrides
        or "incomplete_phase3_evidence" in overrides
        or "phase2_incomplete_spec_evidence" in overrides
    ):
        return "neutral", "Incomplete Risk Assessment - Non-Blocking Warning"

    # Any unclassified INCOMPLETE fails closed
    return "failure", "Incomplete Risk Assessment - Blocked (Unclassified Failure)"


def build_report(service, result, p1, p2):
    """Markdown text for the check summary / PR comment."""
    dec = result.get("decision", "INCOMPLETE")
    conclusion, _ = classify_check_outcome(result)
    if dec == "HIGH_RISK":
        icon = "🔴 HIGH RISK"
    elif dec == "INCOMPLETE":
        icon = "🟡 INCOMPLETE ASSESSMENT (Non-Blocking Warning)" if conclusion == "neutral" else "🔴 INCOMPLETE ASSESSMENT (Blocked)"
    else:
        icon = "🟢 LOW RISK"
    f = result.get("features") or {}
    p3_source = result.get("phase3_evidence_source", "unknown")
    p3_status = result.get("phase3_status", "unknown")
    coupling_idx = (p1 or {}).get("coupling_index", 0.0)
    coupling_status = (
        f"**{coupling_idx}** ⚠️ *(High Coupling Advisory > 0.50)*"
        if coupling_idx > 0.5
        else f"**{coupling_idx}** ✅"
    )
    err_rate = f.get("error_rate_pct")
    err_rate_str = f"{err_rate}%" if err_rate is not None else "Unavailable (Incomplete)"
    err_src = result.get("error_rate_source") or "unknown"
    if err_src == "probe_derived":
        err_src_display = "`probe_derived` *(synthetic health/root-path HTTP probes only; not application-wide traffic)*"
    elif err_src == "otel_server_traces":
        err_src_display = "`otel_server_traces` *(inbound SERVER application spans; excludes CLIENT/startup/health/exporter spans)*"
    elif err_src == "prometheus_metrics":
        err_src_display = "`prometheus_metrics` *(service request telemetry)*"
    elif err_src == "unavailable":
        err_src_display = "`unavailable` *(no valid application request or probe error-rate measurement)*"
    else:
        err_src_display = f"`{err_src}`"
    err_complete = result.get("error_rate_complete")
    if err_complete is None:
        err_complete = err_rate is not None
    err_complete_str = "Complete" if err_complete else "Incomplete"
    depth_val = f.get("max_call_depth")
    depth_str = f"{int(depth_val)} hops" if depth_val is not None else "Unavailable (Incomplete)"
    sync_val = f.get("sync_call_count")
    sync_str = str(int(sync_val)) if sync_val is not None else "Unavailable (Incomplete)"
    score_str = f"**{result['cscore']}**" if result.get("cscore") is not None else "**N/A (Incomplete)**"
    lines = [
        f"## C-Score Report: `{service}`",
        f"### {icon} - C-Score {score_str} (threshold {result['threshold']})",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Blast Radius | **{p2['blast_radius']}** ({p2['api_changes']} breaking changes x {p2['downstream_count']} consumers) |",
        f"| API Contract Evidence | `{p2.get('spec_status') or 'unspecified'}` |",
        f"| Coupling Index | {coupling_status} |",
        f"| Commit Frequency (30d) | {f.get('commit_freq', 0.0)} |",
        f"| Co-Deploy Rate | {f.get('co_deploy_rate', 0.0)} |",
        f"| Downstream Services | {', '.join(p2['downstream_services']) or 'none'} |",
        f"| Phase 3 Evidence Source | `{p3_source}` ({p3_status}) |",
        f"| Max Call Depth (Phase 3) | {depth_str} |",
        f"| Sync Call Count (Phase 3) | {sync_str} |",
        f"| Error Rate % (Phase 3) | {err_rate_str} |",
        f"| Error Rate Source | {err_src_display} |",
        f"| Error Rate Evidence | {err_complete_str} |",
        f"| Pod Restarts (Phase 3) | {int(f.get('pod_restarts', 0))} |",
    ]
    if result.get("docker_container_restart_count") is not None:
        lines.append(f"| Docker Container Restarts | {int(result['docker_container_restart_count'])} |")
    ml_raw_str = (
        f"**{result['ml_cscore']}** ({result.get('ml_decision', 'N/A')})"
        if result.get("ml_cscore") is not None
        else "N/A (Not Scored)"
    )
    overrides = ", ".join(result.get("governance_overrides") or []) or "none"
    lines.append(f"| ML Raw C-Score | {ml_raw_str} |")
    lines.append(f"| Governance Override | `{overrides}` |")
    if dec == "INCOMPLETE":
        missing_list = ", ".join(result.get("missing_features") or []) or "unspecified"
        if conclusion == "neutral":
            lines += [
                "",
                f"> **Developer Warning (Non-Blocking):** C-Score could not generate a risk score (`cscore=None`) because required assessment evidence is unavailable (missing: `{missing_list}`). This check is marked `neutral` and does not block merge.",
            ]
        else:
            lines += [
                "",
                f"> **Blocked (Execution/Integrity Failure):** Assessment could not complete safely (`{result.get('phase3_error') or 'technical/security failure'}`).",
            ]
    if result.get("phase3_error"):
        lines += ["", f"**Phase 3 Notice:** {result['phase3_error']}"]
    if (p2 or {}).get("breaking_messages"):
        lines += ["", "**Breaking API changes:**"] + [f"- {m}" for m in p2["breaking_messages"]]
    api_meta = (p2 or {}).get("api_evidence_metadata")
    if isinstance(api_meta, dict) and api_meta.get("source_type") == "spring_boot_static_annotations":
        lines += [
            "",
            f"**Phase 2 Source Inventory:** `spring_boot_static_annotations` "
            f"(controllers={api_meta.get('controllers_examined', 0)}, routes={api_meta.get('routes_discovered', 0)}, "
            f"breaking={api_meta.get('breaking_changes_detected', 0)}, unsupported={len(api_meta.get('unsupported_patterns') or [])})",
        ]
    if (p2 or {}).get("limitations"):
        lines += ["", "**Phase 2 Limitations:**"] + [f"- {lim}" for lim in p2["limitations"][:5]]
    lines += _format_resource_analysis(result.get("resource_usage"))
    shadow_preds = result.get("shadow_predictions")
    if isinstance(shadow_preds, dict) and shadow_preds:
        lines += [
            "",
            "### Research Model Comparison (Non-Authoritative)",
            "| Candidate Model | Status | C-Score | Threshold | Decision |",
            "|---|---|---|---|---|",
        ]
        for key, pred in shadow_preds.items():
            st = pred.get("status", "unknown")
            cs = f"{pred['cscore']}%" if pred.get("cscore") is not None else "N/A"
            th = f"{pred['threshold']}%" if pred.get("threshold") is not None else "N/A"
            dc = pred.get("decision") or "N/A"
            lines.append(f"| `{key}` | `{st}` | {cs} | {th} | {dc} |")
    return "\n".join(lines)


def build_batch_report(entries: list[tuple[str, dict, dict, dict]], overall_conclusion: str, overall_title: str) -> str:
    """Build a deterministic multi-service GitHub Check report with per-service P1/P2/P3 sections."""
    ordered = sorted(entries, key=lambda item: str(item[0]))
    lines = [
        f"## C-Score Multi-Service Report ({len(ordered)} services)",
        f"### {overall_title} (`{overall_conclusion}`)",
        "",
        "| Service | Decision | C-Score | Coupling | Blast Radius | Error Rate | Conclusion |",
        "|---|---|---|---|---|---|---|",
    ]
    for svc_name, res, svc_p1, svc_p2 in ordered:
        conc, _ = classify_check_outcome(res)
        cscore_str = str(res["cscore"]) if res.get("cscore") is not None else "N/A"
        f = res.get("features") or {}
        err_val = f.get("error_rate_pct")
        err_str = f"{err_val}%" if err_val is not None else "Unavailable"
        c_idx = (svc_p1 or {}).get("coupling_index", 0.0)
        br = (svc_p2 or {}).get("blast_radius", res.get("blast_radius", 0))
        lines.append(f"| `{svc_name}` | {res.get('decision', 'INCOMPLETE')} | {cscore_str} | {c_idx} | {br} | {err_str} | `{conc}` |")

    for svc_name, res, svc_p1, svc_p2 in ordered:
        lines += ["", "---", "", build_report(svc_name, res, svc_p1, svc_p2)]
    return "\n".join(lines)
