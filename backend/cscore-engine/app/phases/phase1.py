"""Phase 1 - Pre-Build: Commit Frequency, Co-Deploy Rate, Coupling Index.

Everything is computed from the client's GitHub commit history.
A "service" = a top-level folder of the repo (e.g. order-service/).
"""
from datetime import datetime, timedelta, timezone

from app.github.client import gh_get

IGNORE_FOLDERS = {".github", "ci-cd-engine", "docs", "node_modules"}
DOC_EXTENSIONS = (".md", ".txt", ".rst", ".adoc")
HISTORY_DAYS = 30
MAX_COMMITS = 30  # limit GitHub API calls
MIN_COMMITS = 5
BULK_SERVICE_LIMIT = 5


def is_comment_or_doc_only_patch(filename: str, patch: str | None) -> bool:
    """Return True when a PR file change only touches docs, comments, blank lines, or reordered imports."""
    if filename.lower().endswith(DOC_EXTENSIONS):
        return True
    if not patch:
        return False

    added_lines, removed_lines = [], []
    for line in patch.splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added_lines.append(line[1:].strip())
        elif line.startswith("-"):
            removed_lines.append(line[1:].strip())

    if not added_lines and not removed_lines:
        return True

    comment_prefixes = ("//", "#", "/*", "*", "*/", "<!--", "-->")
    added_imports, removed_imports = [], []

    for text in added_lines:
        if not text or text.startswith(comment_prefixes):
            continue
        if text.startswith("import "):
            added_imports.append(text)
        else:
            return False

    for text in removed_lines:
        if not text or text.startswith(comment_prefixes):
            continue
        if text.startswith("import "):
            removed_imports.append(text)
        else:
            return False

    # Purely reordered imports (same set added & removed) are non-functional;
    # actually adding or removing an import is treated as a real code change.
    return sorted(added_imports) == sorted(removed_imports)


def service_of(file_path: str):
    """'order-service/src/app.js' -> 'order-service' (None for root files)."""
    if "/" not in file_path:
        return None
    folder = file_path.split("/")[0]
    return None if folder in IGNORE_FOLDERS else folder


def services_in_files(file_paths):
    return sorted({s for s in (service_of(p) for p in file_paths) if s})


def is_noise_commit(c: dict) -> bool:
    if len(c.get("parents", [])) > 1:
        return True
    author = c.get("author") or {}
    login = (author.get("login") or "").lower()
    if author.get("type") == "Bot" or login.endswith("[bot]"):
        return True
    msg = (c.get("commit", {}).get("message") or "").lower()
    return msg.startswith("merge pull request") or msg.startswith("merge branch")


def get_pr_services(installation_id, full_name, pr_number):
    """Which services does this Pull Request change?"""
    files = gh_get(installation_id, f"/repos/{full_name}/pulls/{pr_number}/files",
                   params={"per_page": 100})
    return services_in_files([f["filename"] for f in files])


def get_pr_service_changes(installation_id, full_name, pr_number) -> dict[str, bool]:
    """Return {service: has_functional_code_changes} for services touched in the PR."""
    files = gh_get(installation_id, f"/repos/{full_name}/pulls/{pr_number}/files",
                   params={"per_page": 100})
    service_functional: dict[str, bool] = {}
    for f in files:
        svc = service_of(f["filename"])
        if not svc:
            continue
        is_functional = not is_comment_or_doc_only_patch(f["filename"], f.get("patch"))
        service_functional[svc] = service_functional.get(svc, False) or is_functional
    return dict(sorted(service_functional.items()))


def get_phase1_features(installation_id, full_name, service):
    since = (datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)).isoformat()
    raw = gh_get(installation_id, f"/repos/{full_name}/commits",
                 params={"path": service, "since": since, "per_page": MAX_COMMITS})

    commits = [c for c in raw if not is_noise_commit(c)]
    commit_freq = len(commits)

    co_deploy_commits = 0
    counted = 0
    for c in commits:
        detail = gh_get(installation_id, f"/repos/{full_name}/commits/{c['sha']}")
        touched = services_in_files([f["filename"] for f in detail.get("files", [])])
        if len(touched) >= BULK_SERVICE_LIMIT:
            continue
        counted += 1
        if len(touched) > 1:
            co_deploy_commits += 1
    co_deploy_rate = co_deploy_commits / counted if counted else 0.0

    coupling_index = round(co_deploy_rate, 3) if counted >= MIN_COMMITS else 0.0

    return {
        "commit_freq": round(commit_freq, 4),
        "co_deploy_rate": round(co_deploy_rate, 4),
        "coupling_index": coupling_index,
    }
