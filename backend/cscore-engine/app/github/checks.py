"""GitHub Checks API (green/red check) and PR comments."""
import requests

from app.github.client import API, get_installation_token


def _headers(installation_id):
    token = get_installation_token(installation_id)
    return {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}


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


def ensure_branch_protection(installation_id, full_name, branch=None, check_name="C-Score") -> bool:
    """Automatically require the C-Score check on the repo's default branch so GitHub
    disables the Merge button while checks are in_progress or failed.
    Requires the GitHub App to have 'Administration: Read & Write' permission.
    """
    try:
        headers = _headers(installation_id)
        if not branch:
            repo_resp = requests.get(f"{API}/repos/{full_name}", headers=headers, timeout=20)
            if repo_resp.status_code != 200:
                print(f"[protection] Could not fetch default branch for {full_name} ({repo_resp.status_code})")
                return False
            branch = repo_resp.json().get("default_branch", "main")

        prot_url = f"{API}/repos/{full_name}/branches/{branch}/protection"
        existing = requests.get(prot_url, headers=headers, timeout=20)

        if existing.status_code == 200:
            data = existing.json()
            rsc = data.get("required_status_checks") or {}
            contexts = list(rsc.get("contexts") or [])
            for chk in rsc.get("checks") or []:
                ctx = chk.get("context")
                if ctx and ctx not in contexts:
                    contexts.append(ctx)

            admins_enforced = (data.get("enforce_admins") or {}).get("enabled", False)
            if check_name in contexts and admins_enforced:
                return True

            if check_name not in contexts:
                contexts.append(check_name)

            patch_resp = requests.patch(
                f"{prot_url}/required_status_checks",
                headers=headers,
                json={"strict": rsc.get("strict", False), "contexts": contexts},
                timeout=20,
            )
            if not admins_enforced:
                requests.post(f"{prot_url}/enforce_admins", headers=headers, timeout=20)
            if patch_resp.status_code in (200, 201):
                print(f"[protection] Updated branch protection on {full_name}:{branch} to require '{check_name}'")
                return True
            print(f"[protection] Failed updating branch protection on {full_name}:{branch} ({patch_resp.status_code})")
            return False

        if existing.status_code == 404:
            put_resp = requests.put(
                prot_url,
                headers=headers,
                json={
                    "required_status_checks": {"strict": False, "contexts": [check_name]},
                    "enforce_admins": True,
                    "required_pull_request_reviews": None,
                    "restrictions": None,
                },
                timeout=20,
            )
            if put_resp.status_code in (200, 201):
                print(f"[protection] Enabled branch protection on {full_name}:{branch} requiring '{check_name}'")
                return True
            print(f"[protection] Could not enable branch protection on {full_name}:{branch} ({put_resp.status_code}): {put_resp.text}")
            return False

        if existing.status_code == 403:
            print(f"[protection] 403 Forbidden on {full_name}:{branch} — grant 'Administration: Read & Write' to the GitHub App.")
            return False

        print(f"[protection] Unexpected status {existing.status_code} checking protection on {full_name}:{branch}")
        return False
    except Exception as e:
        print(f"[protection] Error ensuring branch protection on {full_name}: {e}")
        return False


def build_report(service, result, p1, p2):
    """Markdown text for the check summary / PR comment."""
    icon = "🔴 HIGH RISK" if result["decision"] == "HIGH_RISK" else "🟢 LOW RISK"
    f = result["features"]
    coupling_status = (
        f"**{p1['coupling_index']}** ⚠️ *(High Coupling Advisory > 0.50)*"
        if p1["coupling_index"] > 0.5
        else f"**{p1['coupling_index']}** ✅"
    )
    lines = [
        f"## C-Score Report: `{service}`",
        f"### {icon} - C-Score **{result['cscore']}** (threshold {result['threshold']})",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Blast Radius | **{p2['blast_radius']}** ({p2['api_changes']} breaking changes x {p2['downstream_count']} consumers) |",
        f"| Coupling Index | {coupling_status} |",
        f"| Commit Frequency (30d) | {f['commit_freq']} |",
        f"| Co-Deploy Rate | {f['co_deploy_rate']} |",
        f"| Downstream Services | {', '.join(p2['downstream_services']) or 'none'} |",
        f"| Max Call Depth (Phase 3) | {int(f.get('max_call_depth', 0))} hops |",
        f"| Sync Call Count (Phase 3) | {int(f.get('sync_call_count', 0))} |",
        f"| Error Rate % (Phase 3) | {f.get('error_rate_pct', 0)}% |",
        f"| Pod Restarts (Phase 3) | {int(f.get('pod_restarts', 0))} |",
    ]
    if p2["breaking_messages"]:
        lines += ["", "**Breaking API changes:**"] + [f"- {m}" for m in p2["breaking_messages"]]
    return "\n".join(lines)
