"""GitHub Checks API (green/red check) and PR comments."""
from typing import Optional
import requests

from app.github.client import API, get_installation_token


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
    """Show an 'in progress' check on the PR. Returns the check id."""
    r = requests.post(
        f"{API}/repos/{full_name}/check-runs",
        headers=_headers(installation_id),
        json={"name": "C-Score", "head_sha": head_sha, "status": "in_progress"},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["id"]


def complete_check(installation_id, full_name, check_id, conclusion, title, summary):
    """conclusion: 'success' (green) | 'failure' (red) | 'neutral'."""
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


def build_report(service, result, p1, p2):
    """Markdown text for the check summary / PR comment."""
    if result["decision"] == "HIGH_RISK":
        icon = "🔴 HIGH RISK"
    elif result["decision"] == "INCOMPLETE":
        icon = "🟡 INCOMPLETE ASSESSMENT"
    else:
        icon = "🟢 LOW RISK"
    f = result["features"]
    p3_source = result.get("phase3_evidence_source", "unknown")
    p3_status = result.get("phase3_status", "unknown")
    coupling_status = (
        f"**{p1['coupling_index']}** ⚠️ *(High Coupling Advisory > 0.50)*"
        if p1["coupling_index"] > 0.5
        else f"**{p1['coupling_index']}** ✅"
    )
    score_str = f"**{result['cscore']}**" if result.get("cscore") is not None else "**N/A (Incomplete)**"
    lines = [
        f"## C-Score Report: `{service}`",
        f"### {icon} - C-Score {score_str} (threshold {result['threshold']})",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Blast Radius | **{p2['blast_radius']}** ({p2['api_changes']} breaking changes x {p2['downstream_count']} consumers) |",
        f"| Coupling Index | {coupling_status} |",
        f"| Commit Frequency (30d) | {f['commit_freq']} |",
        f"| Co-Deploy Rate | {f['co_deploy_rate']} |",
        f"| Downstream Services | {', '.join(p2['downstream_services']) or 'none'} |",
        f"| Phase 3 Evidence Source | `{p3_source}` ({p3_status}) |",
        f"| Max Call Depth (Phase 3) | {int(f.get('max_call_depth', 0))} hops |",
        f"| Sync Call Count (Phase 3) | {int(f.get('sync_call_count', 0))} |",
        f"| Error Rate % (Phase 3) | {f.get('error_rate_pct', 0)}% |",
        f"| Pod Restarts (Phase 3) | {int(f.get('pod_restarts', 0))} |",
    ]
    if result.get("docker_container_restart_count") is not None:
        lines.append(f"| Docker Container Restarts | {int(result['docker_container_restart_count'])} |")
    if result.get("ml_cscore") is not None:
        overrides = ", ".join(result.get("governance_overrides") or []) or "none"
        lines.append(f"| ML Raw C-Score | **{result['ml_cscore']}** ({result.get('ml_decision', 'N/A')}) | Overrides: `{overrides}` |")
    if result.get("phase3_error"):
        lines += ["", f"**Phase 3 Notice:** {result['phase3_error']}"]
    if p2["breaking_messages"]:
        lines += ["", "**Breaking API changes:**"] + [f"- {m}" for m in p2["breaking_messages"]]
    return "\n".join(lines)
