"""Phase 1 - Pre-Build: Git Evolution and Historical Service Coupling Analysis.

Collects repository commit history within a defined UTC time window, validates
commit timestamps, deduplicates commits, attributes changes using evidence-based
service discovery, and computes pairwise Jaccard historical co-change similarity.

Note: Historical co-change similarity measures co-evolution in Git history only;
it does NOT establish an actual architectural or runtime dependency.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.github.client import gh_get
from app.phases.discovery import discover_services, is_non_service_dir

HISTORY_DAYS = 30
PER_PAGE = 100
MAX_PAGES = 10

GENERATED_FILE_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pipfile.lock",
    "cargo.lock",
}
GENERATED_FILE_SUFFIXES = (".min.js", ".min.css", ".map", ".pyc", ".pyo", ".log")
IGNORED_PATH_SEGMENTS = {
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "coverage",
    ".venv",
    "venv",
}


def _normalize_repo_path(file_path: str) -> str:
    normalized = file_path.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.strip("/")


def is_ignored_file(file_path: str) -> bool:
    """Return True for lockfiles, build outputs, caches, or generated files."""
    normalized = _normalize_repo_path(file_path)
    if not normalized:
        return True
    parts = normalized.split("/")
    filename = parts[-1].lower()
    if filename in GENERATED_FILE_NAMES:
        return True
    if any(filename.endswith(suffix) for suffix in GENERATED_FILE_SUFFIXES):
        return True
    if any(seg.lower() in IGNORED_PATH_SEGMENTS for seg in parts[:-1]):
        return True
    return False


def service_of(file_path: str, confirmed_services: Optional[set[str] | list[str]] = None) -> Optional[str]:
    """Map a repository-relative file path to its owning service, or None.

    Root-level files (without '/') and ignored/generated files return None.
    When `confirmed_services` is provided, only confirmed services are returned.
    """
    normalized = _normalize_repo_path(file_path)
    if "/" not in normalized or is_ignored_file(normalized):
        return None
    folder = normalized.split("/")[0]
    if is_non_service_dir(folder):
        return None
    if confirmed_services is not None:
        return folder if folder in confirmed_services else None
    return folder


def services_in_files(file_paths, confirmed_services: Optional[set[str] | list[str]] = None) -> list[str]:
    """Return sorted unique services touched by `file_paths`."""
    return sorted({s for s in (service_of(p, confirmed_services=confirmed_services) for p in file_paths) if s})


def _fetch_paginated(
    installation_id: int,
    path: str,
    params: Optional[dict[str, Any]] = None,
    max_pages: int = MAX_PAGES,
    per_page: int = PER_PAGE,
) -> tuple[list[dict], bool, int]:
    """Paginate through a GitHub list endpoint using `gh_get`."""
    items: list[dict] = []
    base_params = dict(params or {})
    base_params["per_page"] = per_page
    pages_fetched = 0

    for page in range(1, max_pages + 1):
        page_params = dict(base_params)
        page_params["page"] = page
        batch = gh_get(installation_id, path, params=page_params)
        pages_fetched += 1
        if not isinstance(batch, list) or not batch:
            return items, True, pages_fetched
        items.extend(batch)
        if len(batch) < per_page:
            return items, True, pages_fetched

    return items, False, pages_fetched


def _parse_commit_timestamp(commit_obj: dict) -> Optional[datetime]:
    """Extract and validate UTC commit timestamp. Returns None if missing/invalid."""
    commit_meta = commit_obj.get("commit") if isinstance(commit_obj.get("commit"), dict) else {}
    raw_ts = (
        (commit_meta.get("committer") or {}).get("date")
        or (commit_meta.get("author") or {}).get("date")
        or commit_obj.get("date")
    )
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def compute_pairwise_co_change(
    services: list[str],
    service_commits: dict[str, set[str]],
) -> list[dict[str, Any]]:
    """Compute pairwise historical co-change Jaccard similarity for discovered services.

    For services A and B:
      J(A, B) = N(A ∩ B) / N(A ∪ B)
    If N(A ∪ B) == 0, reports jaccard_similarity=None and status='insufficient_evidence'.
    """
    ordered = sorted(set(services))
    pairs: list[dict[str, Any]] = []
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            svc_a = ordered[i]
            svc_b = ordered[j]
            commits_a = service_commits.get(svc_a, set())
            commits_b = service_commits.get(svc_b, set())
            n_a = len(commits_a)
            n_b = len(commits_b)
            n_inter = len(commits_a & commits_b)
            n_union = len(commits_a | commits_b)

            if n_union == 0:
                jaccard = None
                status = "insufficient_evidence"
            else:
                jaccard = round(n_inter / n_union, 4)
                status = "computed"

            pairs.append({
                "service_a": svc_a,
                "service_b": svc_b,
                "commits_a": n_a,
                "commits_b": n_b,
                "co_change_commits": n_inter,
                "union_commits": n_union,
                "jaccard_similarity": jaccard,
                "status": status,
                "interpretation_note": (
                    "Historical co-change similarity only; does not establish "
                    "architectural or runtime dependency."
                ),
            })
    return pairs


def get_pr_services(
    installation_id: int,
    full_name: str,
    pr_number: int,
    base_branch: Optional[str] = None,
    repo_id: Optional[int] = None,
) -> list[str]:
    """Return confirmed microservices modified in this Pull Request."""
    files, _, _ = _fetch_paginated(
        installation_id,
        f"/repos/{full_name}/pulls/{pr_number}/files",
        max_pages=MAX_PAGES,
        per_page=100,
    )
    filenames = [f["filename"] for f in files if isinstance(f, dict) and f.get("filename")]
    discovery = discover_services(installation_id, full_name, ref=base_branch, repo_id=repo_id)
    confirmed = (
        set(discovery["confirmed_services"])
        if discovery["discovery_status"] != "unavailable"
        else None
    )
    return services_in_files(filenames, confirmed_services=confirmed)


def get_phase1_features(
    installation_id: int,
    full_name: str,
    service: str,
    base_branch: Optional[str] = None,
    repo_id: Optional[int] = None,
    days: int = HISTORY_DAYS,
    now: Optional[datetime] = None,
    max_pages: int = MAX_PAGES,
) -> dict[str, Any]:
    """Analyze Git evolution and historical service coupling for a repository/service.

    Preserves `commit_freq`, `co_deploy_rate`, and `coupling_index` for backward
    compatibility with the existing ML feature schema and dashboards, while adding
    pairwise Jaccard co-change analysis and explicit evidence/reliability metadata.

    Backward-compatibility note:
      `coupling_index` = 0.5 * min(commit_freq / 24, 1.0) + 0.5 * co_deploy_rate
      is retained only for legacy UI/advisory compatibility; it is an aggregate
      heuristic and does not distinguish specific service pairs or prove runtime coupling.
    """
    window_end = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    window_start = window_end - timedelta(days=days)
    errors: list[str] = []
    limitations: list[str] = []

    # Step 1: Evidence-based service discovery
    discovery = discover_services(installation_id, full_name, ref=base_branch, repo_id=repo_id)
    confirmed_set = set(discovery["confirmed_services"])
    if service and discovery["discovery_status"] == "unavailable":
        # If discovery API is completely unavailable, allow target service to be evaluated
        confirmed_set.add(service)
    limitations.extend(discovery["limitations"])

    # Step 2: Fetch repository commit history with pagination
    commit_params: dict[str, Any] = {
        "since": window_start.isoformat(),
        "until": window_end.isoformat(),
    }
    if base_branch:
        commit_params["sha"] = base_branch

    commits_examined = 0
    commits_processed = 0
    duplicate_commits_removed = 0
    invalid_timestamp_commits = 0
    root_only_commits = 0
    history_complete = True

    service_commits: dict[str, set[str]] = {s: set() for s in confirmed_set}
    if service:
        service_commits.setdefault(service, set())

    raw_commits: list[dict] = []
    api_failed = False
    try:
        raw_commits, history_complete, _ = _fetch_paginated(
            installation_id,
            f"/repos/{full_name}/commits",
            params=commit_params,
            max_pages=max_pages,
            per_page=PER_PAGE,
        )
        if not history_complete:
            limitations.append(
                f"Commit history truncated after {max_pages} pages ({len(raw_commits)} commits); "
                "coupling metrics reflect partial history only."
            )
    except Exception as exc:
        api_failed = True
        history_complete = False
        errors.append(f"Failed to fetch commit history: {exc}")
        limitations.append("Git commit history unavailable due to GitHub API error; zero counts are unconfirmed.")

    # Step 3: Deduplicate, validate timestamps, and attribute commits to services
    seen_shas: set[str] = set()
    commit_touched_services: dict[str, list[str]] = {}

    if not api_failed:
        for c in raw_commits:
            commits_examined += 1
            sha = c.get("sha")
            if not sha:
                continue
            if sha in seen_shas:
                duplicate_commits_removed += 1
                continue
            seen_shas.add(sha)

            ts = _parse_commit_timestamp(c)
            if ts is None:
                invalid_timestamp_commits += 1
                continue
            if ts < window_start or ts > window_end:
                continue

            try:
                detail = gh_get(installation_id, f"/repos/{full_name}/commits/{sha}")
            except Exception as exc:
                history_complete = False
                errors.append(f"Failed to fetch commit detail for {sha[:7]}: {exc}")
                continue

            commits_processed += 1
            files = detail.get("files") if isinstance(detail, dict) else []
            if files and len(files) >= 300:
                history_complete = False
                limitations.append(
                    f"Commit {sha[:7]} returned {len(files)} files (GitHub API caps commit-detail file lists at 300 files); "
                    "file coverage for this commit may be incomplete."
                )
            filenames = [f.get("filename", "") for f in (files or []) if isinstance(f, dict) and f.get("filename")]

            has_root_file = any("/" not in _normalize_repo_path(fn) for fn in filenames)
            touched = services_in_files(filenames, confirmed_services=confirmed_set if confirmed_set else None)
            if has_root_file and not touched:
                root_only_commits += 1

            commit_touched_services[sha] = touched
            for svc in touched:
                service_commits.setdefault(svc, set()).add(sha)

    if invalid_timestamp_commits > 0:
        limitations.append(
            f"Skipped {invalid_timestamp_commits} commit(s) with missing or invalid timestamps."
        )

    # Determine history completeness status
    if api_failed:
        history_status = "unavailable"
    elif commits_examined > 0 and commits_processed == 0 and invalid_timestamp_commits == commits_examined:
        history_status = "invalid_evidence"
        history_complete = False
        limitations.append("All examined commits had missing or invalid timestamps; no valid history available.")
    elif commits_processed == 0 and commits_examined == 0:
        history_status = "empty"
        limitations.append("No commits found in the specified analysis time window.")
    elif not history_complete:
        history_status = "incomplete"
    else:
        history_status = "complete"

    # Step 4: Compute target service legacy metrics + pairwise Jaccard co-change
    target_commits = service_commits.get(service, set())
    commit_freq = len(target_commits)
    co_deploy_commits = sum(
        1 for sha in target_commits if len(commit_touched_services.get(sha, [])) > 1
    )
    co_deploy_rate = (co_deploy_commits / commit_freq) if commit_freq > 0 else 0.0
    coupling_index = round(0.5 * min(commit_freq / 24, 1.0) + 0.5 * co_deploy_rate, 3)

    all_services = sorted(set(confirmed_set) | set(service_commits.keys()))
    all_pairwise = compute_pairwise_co_change(all_services, service_commits)
    target_pairwise = [
        p for p in all_pairwise if p["service_a"] == service or p["service_b"] == service
    ]

    return {
        "commit_freq": round(commit_freq, 4),
        "co_deploy_rate": round(co_deploy_rate, 4),
        "coupling_index": coupling_index,
        "pairwise_co_change": target_pairwise,
        "all_pairwise_co_change": all_pairwise,
        "service_commit_counts": {svc: len(shas) for svc, shas in sorted(service_commits.items())},
        "evidence": {
            "repository": full_name,
            "branch": base_branch or "default",
            "time_window_days": days,
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "commits_examined": commits_examined,
            "commits_processed": commits_processed,
            "duplicate_commits_removed": duplicate_commits_removed,
            "invalid_timestamp_commits": invalid_timestamp_commits,
            "root_only_commits": root_only_commits,
            "discovered_services": sorted(discovery["confirmed_services"]),
            "discovered_services_count": len(discovery["confirmed_services"]),
            "discovery_status": discovery["discovery_status"],
            "uncertain_directories": discovery["uncertain_directories"],
            "history_status": history_status,
            "history_complete": history_complete,
            "errors": errors,
            "limitations": limitations,
        },
    }
