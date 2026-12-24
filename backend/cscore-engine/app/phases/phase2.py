"""Phase 2 - Build: API Contract Analysis, Dependency Detection, and Blast Radius.

Note on Blast Radius:
  `blast_radius = api_changes * downstream_count` is a rough potential-impact
  proxy retained for ML feature compatibility. It does not prove which consumers
  invoke the changed operations unless confirmed API consumer evidence exists.
"""
import base64
from collections import deque
import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Optional
from urllib.parse import urlparse

import requests
import yaml

from app.core import db
from app.github.client import API, get_installation_token

OPENAPI_FILE = "openapi.yaml"
OPENAPI_CANDIDATE_PATHS = (
    "openapi.yaml",
    "openapi.yml",
    "openapi.json",
    "swagger.yaml",
    "swagger.yml",
    "swagger.json",
    "docs/openapi.yaml",
    "docs/openapi.yml",
    "api/openapi.yaml",
    "spec/openapi.yaml",
)

COMPOSE_FILENAMES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
)

INFRA_NAMES = {
    "postgres",
    "postgresql",
    "mysql",
    "mariadb",
    "mongodb",
    "mongo",
    "redis",
    "memcached",
    "rabbitmq",
    "kafka",
    "zookeeper",
    "prometheus",
    "grafana",
    "loki",
    "tempo",
    "jaeger",
    "otel-collector",
    "nginx",
    "traefik",
    "envoy",
    "consul",
    "vault",
    "elasticsearch",
    "opensearch",
    "minio",
}
INFRA_SUFFIXES = (
    "-db",
    "-mongo",
    "-postgres",
    "-mysql",
    "-redis",
    "-kafka",
    "-mq",
    "-cache",
    "-collector",
    "-proxy",
)

_HTTP_URL_RE = re.compile(r"https?://[^\s'\",;]+", re.IGNORECASE)
_UNSUPPORTED_SCHEME_RE = re.compile(
    r"\b(?:grpc|amqp|amqps|kafka|redis|rediss|postgres|postgresql|mysql|mongodb)://[^\s'\",;]+",
    re.IGNORECASE,
)

# In-memory provenance tracker for edges created by auto_discover_dependencies.
# SQLite `service_registry` has no provenance column under the frozen schema, so
# only edges known to be auto-discovered are safely reconciled on removal.
_AUTO_DISCOVERED_EDGES: dict[int, set[tuple[str, str]]] = {}


def is_infrastructure_service(name: str) -> bool:
    """Return True if service name represents a database, cache, broker, or infra proxy."""
    lowered = name.strip().lower()
    return lowered in INFRA_NAMES or any(lowered.endswith(suf) for suf in INFRA_SUFFIXES)


def find_oasdiff():
    """oasdiff may not be on PATH (Go installs it in ~/go/bin)."""
    path = shutil.which("oasdiff")
    if path:
        return path
    candidate = os.path.join(os.path.expanduser("~"), "go", "bin", "oasdiff.exe")
    return candidate if os.path.exists(candidate) else "oasdiff"


def fetch_file(installation_id, full_name, path, ref):
    """Download one file from GitHub at a branch/commit. Returns text or None on 404."""
    token = get_installation_token(installation_id)
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
    r = requests.get(
        f"{API}/repos/{full_name}/contents/{path}",
        headers=headers,
        params={"ref": ref},
        timeout=30,
    )
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return base64.b64decode(r.json()["content"]).decode("utf-8")


def _is_breaking_item(change: dict) -> bool:
    """Check oasdiff JSON item severity (level >= 3 / ERR is breaking)."""
    if not isinstance(change, dict):
        return False
    level = change.get("level")
    if level is None:
        return True
    if isinstance(level, (int, float)):
        return level >= 3
    if isinstance(level, str):
        return level.strip().upper() in ("ERR", "ERROR", "3")
    return True


def count_breaking_changes_detailed(old_text: str, new_text: str) -> dict[str, Any]:
    """Compare two OpenAPI files with oasdiff and return structured status & counts."""
    with tempfile.TemporaryDirectory(prefix="cscore_oasdiff_") as tmp:
        old_path = os.path.join(tmp, "old.yaml")
        new_path = os.path.join(tmp, "new.yaml")
        with open(old_path, "w", encoding="utf-8") as f_old:
            f_old.write(old_text)
        with open(new_path, "w", encoding="utf-8") as f_new:
            f_new.write(new_text)

        try:
            result = subprocess.run(
                [find_oasdiff(), "breaking", old_path, new_path, "--format", "json"],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except Exception as exc:
            return {
                "status": "comparison_error",
                "count": None,
                "messages": [],
                "warnings": [],
                "error": f"oasdiff execution failed: {exc}",
            }

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()

        if result.returncode != 0:
            lower_err = stderr.lower()
            is_invalid = (
                result.returncode == 102
                or "failed to load" in lower_err
                or "unmarshal" in lower_err
                or "invalid" in lower_err
            )
            return {
                "status": "invalid" if is_invalid else "comparison_error",
                "count": None,
                "messages": [],
                "warnings": [],
                "error": stderr or f"oasdiff exited with code {result.returncode}",
            }

        if not stdout:
            return {
                "status": "no_breaking_changes",
                "count": 0,
                "messages": [],
                "warnings": [],
                "error": None,
            }

        try:
            changes = json.loads(stdout)
        except json.JSONDecodeError as exc:
            return {
                "status": "comparison_error",
                "count": None,
                "messages": [],
                "warnings": [],
                "error": f"Could not parse oasdiff JSON output: {exc}",
            }

        if not isinstance(changes, list):
            return {
                "status": "comparison_error",
                "count": None,
                "messages": [],
                "warnings": [],
                "error": "Unexpected non-list JSON output from oasdiff.",
            }

        breaking_messages = []
        warning_messages = []
        for c in changes:
            msg = c.get("text", c.get("id", "breaking change")) if isinstance(c, dict) else str(c)
            if _is_breaking_item(c):
                breaking_messages.append(msg)
            else:
                warning_messages.append(msg)

        status = "breaking_changes_found" if breaking_messages else "no_breaking_changes"
        return {
            "status": status,
            "count": len(breaking_messages),
            "messages": breaking_messages,
            "warnings": warning_messages,
            "error": None,
        }


def count_breaking_changes(old_text, new_text):
    """Backward-compatible wrapper returning (count, messages); raises on invalid/error."""
    res = count_breaking_changes_detailed(old_text, new_text)
    if res["status"] in ("invalid", "comparison_error"):
        raise RuntimeError(res["error"] or f"OpenAPI comparison failed ({res['status']})")
    return res["count"], res["messages"]


def _extract_env_urls(cfg: dict) -> list[str]:
    env = cfg.get("environment", {})
    vals = list(env.values()) if isinstance(env, dict) else (env if isinstance(env, list) else [])
    return [str(v) for v in vals if v is not None]


def discover_dependencies_detailed(
    installation_id,
    full_name,
    repo_id,
    ref=None,
    persist: bool = True,
) -> dict[str, Any]:
    """Discover declared/potential dependencies from Compose files and reconcile safely."""
    limitations: list[str] = []
    discovered_edges: dict[tuple[str, str], dict[str, Any]] = {}
    external_dependencies: list[dict[str, str]] = []
    filtered_infrastructure: set[str] = set()

    if not ref:
        try:
            from app.github.client import gh_get
            ref = gh_get(installation_id, f"/repos/{full_name}").get("default_branch", "main")
        except Exception:
            ref = "main"

    compose_file_used = None
    content = None
    try:
        for filename in COMPOSE_FILENAMES:
            content = fetch_file(installation_id, full_name, filename, ref)
            if content:
                compose_file_used = filename
                break
    except Exception as exc:
        return {
            "discovered_count": 0,
            "edges": [],
            "external_dependencies": [],
            "filtered_infrastructure": [],
            "reconciled_removed": 0,
            "status": "discovery_error",
            "limitations": [f"Failed to fetch Compose file at ref '{ref}': {exc}"],
        }

    if not content:
        return {
            "discovered_count": 0,
            "edges": [],
            "external_dependencies": [],
            "filtered_infrastructure": [],
            "reconciled_removed": 0,
            "status": "no_compose_file",
            "limitations": [f"No Compose file ({', '.join(COMPOSE_FILENAMES)}) found at ref '{ref}'."],
        }

    try:
        data = yaml.safe_load(content)
    except Exception as exc:
        return {
            "discovered_count": 0,
            "edges": [],
            "external_dependencies": [],
            "filtered_infrastructure": [],
            "reconciled_removed": 0,
            "status": "invalid_compose",
            "limitations": [f"Failed to parse {compose_file_used}: {exc}"],
        }

    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        return {
            "discovered_count": 0,
            "edges": [],
            "external_dependencies": [],
            "filtered_infrastructure": [],
            "reconciled_removed": 0,
            "status": "empty_compose",
            "limitations": [f"{compose_file_used} contains no valid 'services' mapping."],
        }

    services = data["services"]
    service_lookup = {s.lower(): s for s in services if isinstance(s, str)}

    def record_edge(consumer: str, provider: str, ev_type: str):
        key = (consumer, provider)
        if key not in discovered_edges:
            discovered_edges[key] = {
                "consumer": consumer,
                "provider": provider,
                "evidence_type": ev_type,
                "evidence_types": [ev_type],
            }
        elif ev_type not in discovered_edges[key]["evidence_types"]:
            discovered_edges[key]["evidence_types"].append(ev_type)

    for consumer, cfg in services.items():
        if not isinstance(consumer, str) or not isinstance(cfg, dict):
            continue
        if is_infrastructure_service(consumer):
            filtered_infrastructure.add(consumer)
            continue

        # 1. Declared Compose depends_on
        deps = cfg.get("depends_on", [])
        dep_names = list(deps.keys()) if isinstance(deps, dict) else (deps if isinstance(deps, list) else [])
        for provider in dep_names:
            if not isinstance(provider, str) or provider == consumer:
                continue
            if is_infrastructure_service(provider):
                filtered_infrastructure.add(provider)
                continue
            if provider in services:
                record_edge(consumer, provider, "declared")

        # 2. Potential dependencies via HTTP/HTTPS URL hostname parsing
        for val_str in _extract_env_urls(cfg):
            for url_match in _HTTP_URL_RE.findall(val_str):
                parsed = urlparse(url_match)
                host = (parsed.hostname or "").lower()
                if not host:
                    continue
                matched_provider = service_lookup.get(host)
                if matched_provider and matched_provider != consumer:
                    if is_infrastructure_service(matched_provider):
                        filtered_infrastructure.add(matched_provider)
                    else:
                        record_edge(consumer, matched_provider, "potential")
                elif host not in ("localhost", "127.0.0.1", "0.0.0.0"):
                    external_dependencies.append({"consumer": consumer, "url": url_match, "host": host})

            for unsup in _UNSUPPORTED_SCHEME_RE.findall(val_str):
                limitations.append(
                    f"Service '{consumer}' references non-HTTP dependency '{unsup.split('://')[0]}://' "
                    "which is not modeled as an OpenAPI HTTP dependency."
                )

    newly_inserted = 0
    reconciled_removed = 0
    if persist:
        # Persist newly discovered edges with explicit 'auto_compose' provenance
        for (consumer, provider) in discovered_edges:
            if db.add_dependency(repo_id, consumer, provider, source="auto_compose"):
                newly_inserted += 1

        # Provenance-aware reconciliation: only remove edges previously recorded as auto-discovered
        current_keys = set(discovered_edges.keys())
        known_auto = db.get_auto_discovered_dependencies(repo_id) | _AUTO_DISCOVERED_EDGES.get(repo_id, set())
        for old_consumer, old_provider in sorted(known_auto - current_keys):
            if db.remove_dependency(repo_id, old_consumer, old_provider):
                reconciled_removed += 1

        _AUTO_DISCOVERED_EDGES[repo_id] = current_keys

        # Check if DB has extra manual/unknown-provenance rows (preserved rather than auto-deleted)
        stored_rows = db.get_all_dependencies(repo_id)
        unknown_provenance = [
            (r["consumer"], r["provider"])
            for r in stored_rows
            if (r["consumer"], r["provider"]) not in current_keys
        ]
        if unknown_provenance:
            limitations.append(
                f"{len(unknown_provenance)} stored service_registry edge(s) have manual/unknown provenance "
                "and were preserved rather than auto-deleted."
            )

        if newly_inserted > 0:
            from app.services.live_logs import add_log
            add_log("phase2", f"[discovery] Auto-discovered {newly_inserted} inter-service dependencies from {compose_file_used}!", level="info")

    return {
        "discovered_count": newly_inserted,
        "edges": list(discovered_edges.values()),
        "external_dependencies": external_dependencies,
        "filtered_infrastructure": sorted(filtered_infrastructure),
        "reconciled_removed": reconciled_removed,
        "status": "complete",
        "limitations": limitations,
    }


def auto_discover_dependencies(installation_id, full_name, repo_id, ref=None) -> int:
    """Backward-compatible wrapper returning count of newly discovered dependencies."""
    try:
        res = discover_dependencies_detailed(installation_id, full_name, repo_id, ref=ref)
        return res["discovered_count"]
    except Exception as e:
        print(f"[discovery] Error during automatic dependency discovery: {e}")
        return 0


def analyze_downstream_impact(
    all_edges: list[dict[str, str]],
    target_service: str,
    edge_evidence_map: Optional[dict[tuple[str, str], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Compute cycle-safe direct and transitive potential downstream consumers."""
    consumers_of: dict[str, set[str]] = {}
    for edge in all_edges:
        consumer = edge.get("consumer")
        provider = edge.get("provider")
        if not consumer or not provider or consumer == provider:
            continue
        if is_infrastructure_service(consumer) or is_infrastructure_service(provider):
            continue
        consumers_of.setdefault(provider, set()).add(consumer)

    direct = sorted(consumers_of.get(target_service, set()) - {target_service})
    visited: set[str] = {target_service, *direct}
    queue: deque[str] = deque(direct)
    transitive: set[str] = set()

    relationships: list[dict[str, Any]] = []
    for c in direct:
        ev = (edge_evidence_map or {}).get((c, target_service), {})
        relationships.append({
            "consumer": c,
            "provider": target_service,
            "hop": "direct",
            "evidence_type": ev.get("evidence_type", "stored_unverified"),
        })

    while queue:
        current = queue.popleft()
        for nxt in sorted(consumers_of.get(current, set())):
            if nxt in visited:
                continue
            visited.add(nxt)
            transitive.add(nxt)
            queue.append(nxt)
            ev = (edge_evidence_map or {}).get((nxt, current), {})
            relationships.append({
                "consumer": nxt,
                "provider": current,
                "hop": "transitive",
                "evidence_type": ev.get("evidence_type", "stored_unverified"),
            })

    transitive_sorted = sorted(transitive)
    all_downstream = sorted(set(direct) | transitive)
    return {
        "direct_consumers": direct,
        "transitive_consumers": transitive_sorted,
        "all_downstream_services": all_downstream,
        "direct_count": len(direct),
        "transitive_count": len(transitive_sorted),
        "total_downstream_count": len(all_downstream),
        "relationships": relationships,
    }


def _discover_openapi_specs(
    installation_id: int,
    full_name: str,
    service: str,
    base_branch: str,
    head_sha: str,
) -> dict[str, Any]:
    """Locate and fetch base/head OpenAPI spec for a service without arbitrary conflicts."""
    candidates = [f"{service}/{rel}" for rel in OPENAPI_CANDIDATE_PATHS]
    for path in candidates:
        try:
            old_text = fetch_file(installation_id, full_name, path, base_branch)
            new_text = fetch_file(installation_id, full_name, path, head_sha)
        except Exception as exc:
            return {
                "selected_path": path,
                "old_text": None,
                "new_text": None,
                "status": "fetch_error",
                "spec_deleted": False,
                "error": f"Failed to fetch '{path}': {exc}",
            }

        if old_text is not None or new_text is not None:
            if old_text is not None and new_text is None:
                return {
                    "selected_path": path,
                    "old_text": old_text,
                    "new_text": None,
                    "status": "missing",
                    "spec_deleted": True,
                    "error": f"OpenAPI specification '{path}' was deleted in this PR.",
                }
            if old_text is None and new_text is not None:
                return {
                    "selected_path": path,
                    "old_text": None,
                    "new_text": new_text,
                    "status": "missing",
                    "spec_deleted": False,
                    "error": f"OpenAPI specification '{path}' is new (missing in base branch '{base_branch}').",
                }
            return {
                "selected_path": path,
                "old_text": old_text,
                "new_text": new_text,
                "status": "available",
                "spec_deleted": False,
                "error": None,
            }

    return {
        "selected_path": None,
        "old_text": None,
        "new_text": None,
        "status": "missing",
        "spec_deleted": False,
        "error": f"No OpenAPI specification found for '{service}' in base or head.",
    }


def get_phase2_features(installation_id, full_name, service, repo_id, base_branch, head_sha):
    limitations: list[str] = []

    # 1. OpenAPI specification discovery & comparison
    spec = _discover_openapi_specs(installation_id, full_name, service, base_branch, head_sha)
    if spec["status"] == "available":
        diff_res = count_breaking_changes_detailed(spec["old_text"], spec["new_text"])
        spec_status = diff_res["status"]
        api_changes = diff_res["count"] if diff_res["count"] is not None else 0
        messages = diff_res["messages"]
        if diff_res["error"]:
            limitations.append(diff_res["error"])
    else:
        spec_status = spec["status"]
        api_changes = 0
        messages = []
        if spec["error"]:
            limitations.append(spec["error"])

    # 2. Ephemeral PR-head dependency discovery & cycle-safe graph traversal
    # Uses head_sha (falling back to base_branch) with persist=False so unmerged PR
    # relationships never contaminate the canonical SQLite service_registry.
    discovery_ref = head_sha or base_branch
    discovery_res = discover_dependencies_detailed(
        installation_id, full_name, repo_id, ref=discovery_ref, persist=False
    )
    limitations.extend(discovery_res["limitations"])
    edge_evidence_map = {
        (e["consumer"], e["provider"]): e for e in discovery_res["edges"]
    }

    if discovery_res["status"] == "complete":
        all_edges = [
            {"consumer": e["consumer"], "provider": e["provider"]}
            for e in discovery_res["edges"]
        ]
    else:
        all_edges = db.get_all_dependencies(repo_id)
    graph = analyze_downstream_impact(all_edges, service, edge_evidence_map=edge_evidence_map)

    direct_count = graph["direct_count"]
    transitive_count = graph["transitive_count"]
    # Confirmed API consumers are 0 unless endpoint-level contract/runtime verification exists
    confirmed_count = 0

    # Retain direct_count as downstream_count for ML feature compatibility
    downstream_count = direct_count
    blast_radius = api_changes * downstream_count

    breaking_without_consumers = api_changes > 0 and graph["total_downstream_count"] == 0
    if breaking_without_consumers:
        limitations.append(
            f"Service '{service}' introduces {api_changes} breaking API change(s), "
            "but 0 downstream consumers are registered; blast_radius=0 does not imply zero risk."
        )

    evidence_complete = (
        spec_status in ("no_breaking_changes", "breaking_changes_found")
        and discovery_res["status"] == "complete"
    )

    return {
        "api_changes": api_changes,
        "downstream_count": downstream_count,
        "blast_radius": blast_radius,
        "breaking_messages": messages,
        "downstream_services": graph["direct_consumers"],
        "direct_consumers": graph["direct_consumers"],
        "transitive_consumers": graph["transitive_consumers"],
        "direct_consumer_count": direct_count,
        "transitive_consumer_count": transitive_count,
        "confirmed_consumer_count": confirmed_count,
        "selected_spec_path": spec["selected_path"],
        "spec_status": spec_status,
        "spec_deleted": spec["spec_deleted"],
        "breaking_without_known_consumers": breaking_without_consumers,
        "dependency_evidence": {
            "discovery_status": discovery_res["status"],
            "relationships": graph["relationships"],
            "external_dependencies": discovery_res["external_dependencies"],
            "filtered_infrastructure": discovery_res["filtered_infrastructure"],
            "reconciled_removed": discovery_res["reconciled_removed"],
        },
        "blast_radius_evidence_complete": evidence_complete,
        "blast_radius_note": (
            "blast_radius = api_changes * direct_consumer_count is a rough potential-impact proxy "
            "retained for ML compatibility; static config does not prove consumers call changed operations."
        ),
        "limitations": limitations,
    }
