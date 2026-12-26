"""Tracks code deployments from GitHub webhooks (PR merge & branch push)
and notifies the Telemetry Collector Latency Drift engine."""
from typing import List, Optional

import requests

from app.core import db
from app.core.config import DEPLOY_BRANCHES, TELEMETRY_COLLECTOR_URL
from app.phases.phase1 import get_pr_services, services_in_files


def notify_telemetry_collector(
    services: List[str],
    version: str,
    commit_sha: str,
    branch: str,
    author: str,
    repository: str,
    pr_number: Optional[int] = None,
) -> bool:
    """Non-blocking notification to telemetry-collector to record a Latency Drift deployment baseline."""
    if not services:
        return False

    payload = {
        "services": services,
        "version": version,
        "commitSha": commit_sha,
        "branch": branch,
        "author": author,
        "repository": repository,
        "deploymentSource": "github-webhook",
    }
    if pr_number is not None:
        payload["prNumber"] = pr_number

    url = f"{TELEMETRY_COLLECTOR_URL}/api/telemetry/drift/deployments"
    try:
        res = requests.post(url, json=payload, timeout=5)
        if res.ok:
            print(f"[deployments] notified telemetry-collector for {services} ({version})")
            return True
        print(f"[deployments] telemetry-collector returned HTTP {res.status_code} for {version}")
        return False
    except Exception as exc:
        # Never break cscore-engine if telemetry-collector is offline
        print(f"[deployments] could not reach telemetry-collector at {url}: {exc}")
        return False


def record_pr_merge_deployment(repo: dict, pr: dict, installation_id: Optional[int]) -> List[str]:
    """Handles a merged Pull Request by recording deploy_events and notifying Latency Drift."""
    full_name = repo["full_name"]
    pr_number = int(pr["number"])
    commit_sha = pr.get("merge_commit_sha") or pr.get("head", {}).get("sha") or ""
    branch = pr.get("base", {}).get("ref") or "main"
    author = (pr.get("merged_by") or pr.get("user") or {}).get("login") or ""

    services: List[str] = []
    if installation_id:
        try:
            services = get_pr_services(installation_id, full_name, pr_number)
        except Exception as exc:
            print(f"[deployments] failed to fetch PR #{pr_number} files: {exc}")

    if not services:
        print(f"[deployments] PR #{pr_number} merged with no detected microservice folder changes.")
        return []

    for svc in services:
        db.add_deploy_event(repo["id"], svc, commit_sha, services)

    short_sha = commit_sha[:7] if commit_sha else ""
    version = f"PR #{pr_number} · {short_sha}" if short_sha else f"PR #{pr_number}"

    notify_telemetry_collector(
        services=services,
        version=version,
        commit_sha=commit_sha,
        branch=branch,
        author=author,
        repository=full_name,
        pr_number=pr_number,
    )
    return services


def record_push_deployment(repo: dict, payload: dict) -> List[str]:
    """Handles a push to a tracked deploy branch (e.g. main/dev) by recording deploy_events
    and notifying Latency Drift."""
    if payload.get("deleted"):
        return []

    ref = str(payload.get("ref") or "")
    if not ref.startswith("refs/heads/"):
        return []

    branch = ref[len("refs/heads/"):]
    if branch not in DEPLOY_BRANCHES:
        return []

    commits = payload.get("commits") or []
    changed_files: List[str] = []
    for commit in commits:
        changed_files.extend(commit.get("added") or [])
        changed_files.extend(commit.get("modified") or [])
        changed_files.extend(commit.get("removed") or [])

    if not changed_files and isinstance(payload.get("head_commit"), dict):
        head = payload["head_commit"]
        changed_files.extend(head.get("added") or [])
        changed_files.extend(head.get("modified") or [])
        changed_files.extend(head.get("removed") or [])

    services = services_in_files(changed_files)
    if not services:
        print(f"[deployments] push to {branch} had no microservice folder changes.")
        return []

    commit_sha = str(payload.get("after") or (payload.get("head_commit") or {}).get("id") or "")
    author = (
        (payload.get("pusher") or {}).get("name")
        or ((payload.get("head_commit") or {}).get("author") or {}).get("username")
        or ((payload.get("head_commit") or {}).get("author") or {}).get("name")
        or ""
    )

    for svc in services:
        db.add_deploy_event(repo["id"], svc, commit_sha, services)

    short_sha = commit_sha[:7] if commit_sha else ""
    version = f"Commit {short_sha} ({branch})" if short_sha else f"Push ({branch})"

    notify_telemetry_collector(
        services=services,
        version=version,
        commit_sha=commit_sha,
        branch=branch,
        author=author,
        repository=repo["full_name"],
    )
    return services
