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
from app.core.provenance import RepoScanCache, make_provenance
from app.github.client import API, get_installation_token
from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY
from app.phases.discovery import (
    COMPOSE_FILENAMES,
    INFRA_COMPOSE_NAMES,
    INFRA_COMPOSE_SUFFIXES,
)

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

# Phase 2 extends discovery's Compose infra exclusions with additional datastores, brokers, and proxies.
INFRA_NAMES = INFRA_COMPOSE_NAMES | {
    "mariadb",
    "memcached",
    "envoy",
    "consul",
    "vault",
    "elasticsearch",
    "opensearch",
    "minio",
}
INFRA_SUFFIXES = INFRA_COMPOSE_SUFFIXES + (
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


def _discover_infra_dependencies(
    installation_id: int,
    full_name: str,
    ref: str,
    scan_cache: Optional["RepoScanCache"] = None,
) -> dict[str, Any]:
    """Scan Kubernetes, Helm, and Terraform manifests for service-to-service references."""
    from app.github.client import gh_get
    from app.core.provenance import RepoScanCache as _RepoScanCache

    cache = scan_cache or _RepoScanCache()
    try:
        tree_paths = cache.get_tree(
            full_name,
            ref,
            lambda: [
                item["path"]
                for item in (
                    gh_get(installation_id, f"/repos/{full_name}/git/trees/{ref}", params={"recursive": "1"}).get("tree", [])
                )
                if item.get("type") == "blob" and item.get("path")
            ],
        )
    except Exception:
        return {"found_manifests": False, "edges": [], "filtered_infrastructure": set(), "limitations": []}

    infra_paths = [
        p for p in tree_paths
        if (
            p.endswith((".yaml", ".yml", ".tf"))
            and (
                any(seg in p.lower() for seg in ("k8s/", "kubernetes/", "helm/", "charts/", "manifests/", "deploy/", "terraform/"))
                or p.lower().endswith(("chart.yaml", "values.yaml", "deployment.yaml", "deployment.yml", "main.tf"))
            )
        )
    ]
    if not infra_paths:
        return {"found_manifests": False, "edges": [], "filtered_infrastructure": set(), "limitations": []}

    edges: dict[tuple[str, str], dict[str, Any]] = {}
    filtered_infra: set[str] = set()
    limitations: list[str] = []
    known_services: set[str] = set()
    parsed_docs: list[tuple[str, Any]] = []

    for path in infra_paths[:40]:
        content = cache.get_file(
            full_name, ref, path, lambda p=path: fetch_file(installation_id, full_name, p, ref)
        )
        if not content:
            continue
        if path.endswith(".tf"):
            # Extract explicit service URL/host references from Terraform blocks
            consumer = path.split("/")[0] if "/" in path else "terraform"
            for m in re.finditer(r"https?://([a-zA-Z0-9][a-zA-Z0-9_-]{1,63})(?::\d+)?", content):
                target = m.group(1).lower()
                if is_infrastructure_service(target):
                    filtered_infra.add(target)
                elif target != consumer:
                    edges[(consumer, target)] = {
                        "consumer": consumer,
                        "provider": target,
                        "evidence_type": "terraform_ref",
                        "raw_target": m.group(0),
                    }
            continue

        try:
            for doc in yaml.safe_load_all(content):
                if isinstance(doc, dict):
                    parsed_docs.append((path, doc))
                    meta = doc.get("metadata") or {}
                    if isinstance(meta, dict) and meta.get("name"):
                        known_services.add(str(meta["name"]).strip().lower())
        except Exception:
            limitations.append(f"Failed to parse infra manifest {path}.")

    for path, doc in parsed_docs:
        kind = str(doc.get("kind") or "").lower()
        meta = doc.get("metadata") or {}
        consumer = str(meta.get("name") or "").strip().lower() if isinstance(meta, dict) else ""
        if not consumer and "/" in path:
            parts = path.split("/")
            consumer = parts[-2].lower() if len(parts) >= 2 else ""
        if not consumer or is_infrastructure_service(consumer):
            continue

        evidence_type = "helm_ref" if ("helm" in path.lower() or "charts" in path.lower() or path.lower().endswith("values.yaml")) else "k8s_env_ref"
        if kind in ("deployment", "statefulset", "daemonset", "job", "cronjob") or "spec" in doc:
            spec = doc.get("spec") or {}
            template = (spec.get("template") or {}) if isinstance(spec, dict) else {}
            pod_spec = (template.get("spec") or {}) if isinstance(template, dict) else {}
            containers = pod_spec.get("containers") if isinstance(pod_spec, dict) else None
            if isinstance(containers, list):
                for c in containers:
                    if not isinstance(c, dict):
                        continue
                    for env_item in (c.get("env") or []):
                        if not isinstance(env_item, dict):
                            continue
                        val = str(env_item.get("value") or "")
                        for m in re.finditer(r"[a-zA-Z][a-zA-Z0-9+.-]*://([a-zA-Z0-9][a-zA-Z0-9_-]{1,63})(?::\d+)?", val):
                            target = m.group(1).lower()
                            if is_infrastructure_service(target):
                                filtered_infra.add(target)
                            elif target != consumer:
                                edges[(consumer, target)] = {
                                    "consumer": consumer,
                                    "provider": target,
                                    "evidence_type": evidence_type,
                                    "raw_target": val,
                                }
                        # Also match K8s DNS names: <svc>.<ns>.svc.cluster.local
                        for m in re.finditer(r"\b([a-zA-Z0-9][a-zA-Z0-9_-]{1,63})\.[a-zA-Z0-9_-]+\.svc\.cluster\.local\b", val):
                            target = m.group(1).lower()
                            if is_infrastructure_service(target):
                                filtered_infra.add(target)
                            elif target != consumer:
                                edges[(consumer, target)] = {
                                    "consumer": consumer,
                                    "provider": target,
                                    "evidence_type": evidence_type,
                                    "raw_target": val,
                                }

    return {
        "found_manifests": True,
        "edges": list(edges.values()),
        "filtered_infrastructure": sorted(filtered_infra),
        "limitations": limitations,
    }


def discover_dependencies_detailed(
    installation_id,
    full_name,
    repo_id,
    ref=None,
    persist: bool = True,
    scan_cache: Optional["RepoScanCache"] = None,
) -> dict[str, Any]:
    """Discover declared/potential dependencies from Compose, Kubernetes, Helm, or Terraform files."""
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
        infra_res = _discover_infra_dependencies(installation_id, full_name, ref, scan_cache=scan_cache)
        if infra_res["found_manifests"]:
            infra_edges = infra_res["edges"]
            reconciled_removed = 0
            if persist and repo_id is not None:
                try:
                    existing_edges = db.get_all_dependencies(repo_id)
                    existing_pairs = {(e["consumer"], e["provider"]) for e in existing_edges}
                    new_pairs = {(e["consumer"], e["provider"]) for e in infra_edges}
                    for e in infra_edges:
                        db.upsert_dependency(repo_id, e["consumer"], e["provider"])
                    stale = existing_pairs - new_pairs
                    for c, p in stale:
                        db.delete_dependency(repo_id, c, p)
                    reconciled_removed = len(stale)
                except Exception:
                    pass
            return {
                "discovered_count": len(infra_edges),
                "edges": infra_edges,
                "external_dependencies": [],
                "filtered_infrastructure": infra_res["filtered_infrastructure"],
                "reconciled_removed": reconciled_removed,
                "status": "complete",
                "limitations": infra_res["limitations"],
            }
        return {
            "discovered_count": 0,
            "edges": [],
            "external_dependencies": [],
            "filtered_infrastructure": [],
            "reconciled_removed": 0,
            "status": "no_compose_file",
            "limitations": [f"No Compose or Kubernetes/Helm/Terraform manifests found at ref '{ref}'."],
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
    compose_to_canonical: dict[str, str] = {}
    for svc_key, cfg in services.items():
        if not isinstance(svc_key, str):
            continue
        canonical = svc_key
        if isinstance(cfg, dict):
            build_val = cfg.get("build")
            raw_ctx = build_val.get("context") if isinstance(build_val, dict) else (build_val if isinstance(build_val, str) else None)
            if isinstance(raw_ctx, str):
                cleaned_ctx = raw_ctx.strip().replace("\\", "/")
                while cleaned_ctx.startswith("./"):
                    cleaned_ctx = cleaned_ctx[2:]
                cleaned_ctx = cleaned_ctx.strip("/")
                if cleaned_ctx and cleaned_ctx != ".":
                    canonical = cleaned_ctx
        compose_to_canonical[svc_key] = canonical

    service_lookup = {s.lower(): compose_to_canonical.get(s, s) for s in services if isinstance(s, str)}

    def record_edge(consumer: str, provider: str, ev_type: str):
        c_name = compose_to_canonical.get(consumer, consumer)
        p_name = compose_to_canonical.get(provider, provider)
        if c_name == p_name:
            return
        key = (c_name, p_name)
        if key not in discovered_edges:
            discovered_edges[key] = {
                "consumer": c_name,
                "provider": p_name,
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


def _normalize_route_path(prefix: str, suffix: str) -> str:
    combined = f"/{prefix.strip('/')}/{suffix.strip('/')}" if prefix or suffix else "/"
    cleaned = re.sub(r"/+", "/", combined).rstrip("/")
    return cleaned or "/"


def _extract_annotation_paths(arg_str: str) -> tuple[list[str], bool]:
    """Extract literal path(s) from Spring mapping annotation arguments. Returns (paths, has_unresolved)."""
    s = (arg_str or "").strip()
    if not s:
        return [""], False
    # Look for explicit path=/value= attribute first, or leading positional literal/array
    target = s
    m_attr = re.search(r"\b(?:value|path)\s*=\s*(\{[^}]*\}|\[[^\]]*\]|\"[^\"]*\")", s)
    if m_attr:
        target = m_attr.group(1)
    elif s.startswith("{"):
        m_arr = re.match(r"(\{[^}]*\})", s)
        if m_arr:
            target = m_arr.group(1)
    elif s.startswith("["):
        m_karr = re.match(r"(\[[^\]]*\])", s)
        if m_karr:
            target = m_karr.group(1)
    elif s.startswith('"'):
        m_lit = re.match(r"(\"[^\"]*\")", s)
        if m_lit:
            target = m_lit.group(1)
    else:
        # e.g. @RequestMapping(method = RequestMethod.GET) without path
        if re.match(r"^(?:method|produces|consumes|headers|params)\s*=", s):
            return [""], False
        return [], True

    literals = re.findall(r"\"([^\"]*)\"", target)
    if not literals:
        return [], True
    # Detect unresolved concatenation or placeholders like ${...}
    if "${" in target or "+" in re.sub(r"\"[^\"]*\"", "", target):
        return literals, True
    return literals, False


def _extract_request_methods(arg_str: str) -> list[str]:
    methods = re.findall(r"RequestMethod\.(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)", arg_str or "")
    return list(dict.fromkeys(methods))


def _strip_java_kotlin_comments(src: str) -> tuple[str, list[tuple[int, int]], bool]:
    """Lexically strip // and /* */ comments while preserving string literals (including Kotlin raw strings)."""
    out: list[str] = []
    string_ranges: list[tuple[int, int]] = []
    n = len(src)
    i = 0
    unterminated = False

    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        # Line comment
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Block comment
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            closed = False
            while i < n:
                if src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    closed = True
                    break
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            if not closed:
                unterminated = True
            continue

        # Kotlin triple-quoted raw string
        if src.startswith('"""', i):
            start = i
            out.append('"""')
            i += 3
            closed = False
            while i < n:
                if src.startswith('"""', i):
                    out.append('"""')
                    i += 3
                    closed = True
                    break
                out.append(src[i])
                i += 1
            if not closed:
                unterminated = True
            string_ranges.append((start, i))
            continue

        # Normal string literal
        if ch == '"':
            start = i
            out.append(ch)
            i += 1
            while i < n:
                c = src[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                elif c == '"':
                    break
            string_ranges.append((start, i))
            continue

        # Char literal
        if ch == "'":
            start = i
            out.append(ch)
            i += 1
            while i < n:
                c = src[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                elif c == "'":
                    break
            string_ranges.append((start, i))
            continue

        out.append(ch)
        i += 1

    return "".join(out), string_ranges, unterminated


def _in_string_ranges(pos: int, ranges: list[tuple[int, int]]) -> bool:
    for start, end in ranges:
        if start <= pos < end:
            return True
    return False


def _extract_balanced_param_list(tail: str) -> tuple[Optional[str], bool]:
    """Extract balanced (...) parameter list for the method signature following a mapping annotation."""
    # Skip any other method annotations like @ResponseStatus(...) before the method name
    idx = 0
    n = len(tail)
    in_str = False
    while idx < n:
        c = tail[idx]
        if c == '"':
            in_str = not in_str
        elif not in_str and c in ("{", ";"):
            break
        elif not in_str and c == "(":
            # Check if this '(' belongs to a preceding @Annotation
            before = tail[:idx].rstrip()
            if re.search(r"@\w+$", before):
                # Skip balanced annotation args
                depth = 1
                idx += 1
                while idx < n and depth > 0:
                    if tail[idx] == "(":
                        depth += 1
                    elif tail[idx] == ")":
                        depth -= 1
                    idx += 1
                continue
            # Found method parameter list '('
            start = idx + 1
            depth = 1
            idx += 1
            while idx < n and depth > 0:
                if tail[idx] == "(":
                    depth += 1
                elif tail[idx] == ")":
                    depth -= 1
                idx += 1
            if depth != 0:
                return None, True
            return tail[start:idx - 1], False
        idx += 1
    return None, False


def _split_top_level_params(param_str: str) -> list[str]:
    """Split method parameters on commas outside (), <>, [], and quotes."""
    parts: list[str] = []
    cur: list[str] = []
    depth_p = depth_a = depth_b = 0
    in_str = False
    i = 0
    while i < len(param_str):
        c = param_str[i]
        if c == '"' and (i == 0 or param_str[i - 1] != "\\"):
            in_str = not in_str
        elif not in_str:
            if c == "(":
                depth_p += 1
            elif c == ")" and depth_p > 0:
                depth_p -= 1
            elif c == "<":
                depth_a += 1
            elif c == ">" and depth_a > 0:
                depth_a -= 1
            elif c == "[":
                depth_b += 1
            elif c == "]" and depth_b > 0:
                depth_b -= 1
            elif c == "," and depth_p == 0 and depth_a == 0 and depth_b == 0:
                parts.append("".join(cur).strip())
                cur = []
                i += 1
                continue
        cur.append(c)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_method_params(param_str: str, is_kotlin: bool = False) -> tuple[set[str], Optional[str], bool]:
    """Extract required parameter names (@PathVariable/@RequestParam) and @RequestBody type from Java or Kotlin params."""
    req_params: set[str] = set()
    body_type: Optional[str] = None
    unparseable = False

    for raw_param in _split_top_level_params(param_str):
        if not any(tok in raw_param for tok in ("@PathVariable", "@RequestParam", "@RequestBody")):
            continue

        m_pv_rp = re.search(r"@(PathVariable|RequestParam)\s*(?:\(([^)]*)\))?", raw_param)
        if m_pv_rp:
            ann_args = m_pv_rp.group(2) or ""
            rest = raw_param[m_pv_rp.end():].strip()
            # Strip trailing default value in Kotlin (= ...)
            has_kt_default = False
            if is_kotlin and "=" in rest:
                rest, _ = rest.split("=", 1)
                rest = rest.strip()
                has_kt_default = True

            param_name = None
            is_nullable = False
            if is_kotlin:
                m_kt = re.match(r"^(?:@\w+(?:\([^)]*\))?\s*)*(?:val\s+|var\s+)?([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w.<>,\s]*\??)$", rest)
                if m_kt:
                    param_name = m_kt.group(1)
                    is_nullable = m_kt.group(2).strip().endswith("?")
                else:
                    unparseable = True
            else:
                m_java = re.match(r"^(?:@\w+(?:\([^)]*\))?\s*)*(?:final\s+)?([A-Za-z_][\w.<>?,\s]*?)\s+([A-Za-z_]\w*)$", rest)
                if m_java:
                    param_name = m_java.group(2)
                else:
                    unparseable = True

            m_name = re.search(r"\b(?:name|value)\s*=\s*\"([^\"]+)\"", ann_args) or re.match(r"^\s*\"([^\"]+)\"\s*$", ann_args)
            if m_name:
                param_name = m_name.group(1)
            norm_args = ann_args.replace(" ", "").lower()
            is_optional = (
                "required=false" in norm_args
                or "defaultvalue=" in norm_args
                or has_kt_default
                or is_nullable
            )
            if param_name and not is_optional:
                req_params.add(param_name)

        m_rb = re.search(r"@RequestBody\s*(?:\(([^)]*)\))?", raw_param)
        if m_rb:
            rest_b = raw_param[m_rb.end():].strip()
            if is_kotlin and "=" in rest_b:
                rest_b, _ = rest_b.split("=", 1)
                rest_b = rest_b.strip()
            if is_kotlin:
                m_kt_b = re.match(r"^(?:@\w+(?:\([^)]*\))?\s*)*(?:val\s+|var\s+)?([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w.<>]*)\??$", rest_b)
                if m_kt_b:
                    body_type = m_kt_b.group(2).strip()
                else:
                    unparseable = True
            else:
                m_j_b = re.match(r"^(?:@\w+(?:\([^)]*\))?\s*)*(?:final\s+)?([A-Za-z_][\w.<>]*)\s+[A-Za-z_]\w*$", rest_b)
                if m_j_b:
                    body_type = m_j_b.group(1).strip()
                else:
                    unparseable = True

    return req_params, body_type, unparseable


def extract_spring_boot_api_inventory(files: dict[str, str]) -> dict[str, Any]:
    """Extract a deterministic Spring Boot (Java/Kotlin) HTTP endpoint inventory from controller sources."""
    routes_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    controllers_examined = 0
    unsupported_patterns: list[str] = []

    mapping_re = re.compile(
        r"@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)\s*(?:\(([^)]*)\))?",
        re.MULTILINE,
    )
    method_map = {
        "GetMapping": ["GET"],
        "PostMapping": ["POST"],
        "PutMapping": ["PUT"],
        "DeleteMapping": ["DELETE"],
        "PatchMapping": ["PATCH"],
    }

    for path in sorted(files.keys()):
        raw_src = files[path] or ""
        is_kotlin = path.endswith(".kt")
        src, str_ranges, unterminated = _strip_java_kotlin_comments(raw_src)
        if unterminated:
            unsupported_patterns.append(f"{path}: unterminated comment or raw string literal")

        if any(tok in src for tok in ("RouterFunction", "RouterFunctions.route", "registerMapping(")):
            unsupported_patterns.append(f"{path}: dynamic/functional routing not statically analyzable")
        if "java.lang.reflect" in src:
            unsupported_patterns.append(f"{path}: reflection-based routing not statically analyzable")

        has_ctrl = any(
            not _in_string_ranges(cm.start(), str_ranges)
            for cm in re.finditer(r"@(?:RestController|Controller)\b", src)
        )
        if not has_ctrl:
            continue
        controllers_examined += 1

        # Find class declaration outside string literals
        cls_pos = len(src)
        for cm in re.finditer(r"\bclass\s+[A-Za-z_]\w*", src):
            if not _in_string_ranges(cm.start(), str_ranges):
                cls_pos = cm.start()
                break
        header_src = src[:cls_pos]
        body_src = src[cls_pos:]

        class_prefixes = [""]
        for m_cls_rm in re.finditer(r"@RequestMapping\s*(?:\(([^)]*)\))?", header_src):
            if _in_string_ranges(m_cls_rm.start(), str_ranges):
                continue
            c_paths, c_unres = _extract_annotation_paths(m_cls_rm.group(1) or "")
            if c_unres:
                unsupported_patterns.append(f"{path}: unresolved class-level @RequestMapping path")
            if c_paths:
                class_prefixes = c_paths
            break

        for m in mapping_re.finditer(body_src):
            if _in_string_ranges(cls_pos + m.start(), str_ranges):
                continue
            ann = m.group(1)
            args = m.group(2) or ""
            m_paths, m_unres = _extract_annotation_paths(args)
            if m_unres:
                unsupported_patterns.append(f"{path}: unresolved @{ann} path expression")
                continue

            if ann == "RequestMapping":
                methods = _extract_request_methods(args)
                if not methods:
                    unsupported_patterns.append(f"{path}: @RequestMapping without explicit RequestMethod")
                    methods = ["ANY"]
            else:
                methods = method_map[ann]

            param_str, unbal = _extract_balanced_param_list(body_src[m.end():m.end() + 1200])
            if unbal:
                unsupported_patterns.append(f"{path}: unparseable multiline method signature")
                req_params, body_type = set(), None
            elif param_str is not None:
                req_params, body_type, unparseable = _extract_method_params(param_str, is_kotlin=is_kotlin)
                if unparseable:
                    unsupported_patterns.append(f"{path}: unparseable parameter signature")
            else:
                req_params, body_type = set(), None

            for cp in class_prefixes:
                for mp in (m_paths or [""]):
                    norm_path = _normalize_route_path(cp, mp)
                    for http_method in methods:
                        key = (http_method, norm_path)
                        if key not in routes_by_key:
                            routes_by_key[key] = {
                                "method": http_method,
                                "path": norm_path,
                                "required_params": sorted(req_params),
                                "request_body_type": body_type,
                                "file": path,
                            }
                        else:
                            existing = routes_by_key[key]
                            existing["required_params"] = sorted(set(existing["required_params"]) | req_params)
                            if not existing["request_body_type"] and body_type:
                                existing["request_body_type"] = body_type

    ordered_routes = [routes_by_key[k] for k in sorted(routes_by_key.keys())]
    return {
        "controllers_examined": controllers_examined,
        "routes": ordered_routes,
        "route_count": len(ordered_routes),
        "unsupported_patterns": sorted(set(unsupported_patterns)),
    }


def compare_api_inventories(base_inv: dict[str, Any], head_inv: dict[str, Any]) -> dict[str, Any]:
    """Compare base vs PR-head API inventories and detect breaking endpoint/method/parameter changes."""
    base_map = {(r["method"], r["path"]): r for r in (base_inv.get("routes") or [])}
    head_map = {(r["method"], r["path"]): r for r in (head_inv.get("routes") or [])}
    breaking_messages: list[str] = []
    breaking_changes: list[dict[str, str]] = []

    for key in sorted(base_map.keys()):
        method, path = key
        b_route = base_map[key]
        if key not in head_map:
            same_path_methods = [hm for (hm, hp) in head_map if hp == path]
            if same_path_methods:
                msg = (
                    f"HTTP method removed/changed for '{path}': '{method}' no longer supported "
                    f"(found {', '.join(sorted(same_path_methods))})."
                )
            else:
                msg = f"Endpoint removed or path changed: '{method} {path}'."
            breaking_messages.append(msg)
            breaking_changes.append({"method": method, "path": path, "reason": msg})
            continue

        h_route = head_map[key]
        removed_params = sorted(set(b_route.get("required_params") or []) - set(h_route.get("required_params") or []))
        for rp in removed_params:
            msg = f"Required parameter '{rp}' removed on '{method} {path}'."
            breaking_messages.append(msg)
            breaking_changes.append({"method": method, "path": path, "reason": msg})

        b_body = b_route.get("request_body_type")
        h_body = h_route.get("request_body_type")
        if b_body and h_body and b_body != h_body:
            msg = f"Request body type changed on '{method} {path}': '{b_body}' -> '{h_body}'."
            breaking_messages.append(msg)
            breaking_changes.append({"method": method, "path": path, "reason": msg})

    unsupported = sorted(set(base_inv.get("unsupported_patterns") or []) | set(head_inv.get("unsupported_patterns") or []))
    return {
        "api_changes": len(breaking_messages),
        "breaking_messages": breaking_messages,
        "breaking_changes": breaking_changes,
        "unsupported_patterns": unsupported,
    }


MAX_SOURCE_FILES = 100


def _resolve_commit_sha(installation_id: int, full_name: str, ref: str) -> Optional[str]:
    """Resolve a branch/tag ref to its immutable commit SHA once."""
    if re.fullmatch(r"[0-9a-fA-F]{40}", str(ref or "").strip()):
        return str(ref).strip()
    try:
        from app.github.client import gh_get
        data = gh_get(installation_id, f"/repos/{full_name}/commits/{ref}")
        sha = data.get("sha") if isinstance(data, dict) else None
        return str(sha) if sha else None
    except Exception:
        return None


_MULTI_STACK_SOURCE_EXTS = (
    ".java", ".kt", ".js", ".ts", ".mjs", ".py", ".go", ".cs", ".csproj", ".sln",
    ".php", ".rb", ".rs", ".proto", ".graphql", ".gql",
)
_MULTI_STACK_MANIFEST_NAMES = {
    "package.json", "pom.xml", "build.gradle", "build.gradle.kts",
    "pyproject.toml", "requirements.txt", "go.mod", "composer.json", "Gemfile", "Cargo.toml",
}


def _extract_contract_schema_routes(files: dict[str, str]) -> list[dict[str, Any]]:
    """Extract gRPC (.proto) and GraphQL (.graphql/.gql) operations as source-inferred routes."""
    ops: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    proto_svc_re = re.compile(r"\bservice\s+([A-Za-z_]\w*)\s*\{([^}]*)\}", re.DOTALL)
    proto_rpc_re = re.compile(r"\brpc\s+([A-Za-z_]\w*)\s*\(")
    gql_block_re = re.compile(r"\btype\s+(Query|Mutation|Subscription)\s*\{([^}]*)\}", re.DOTALL)
    gql_field_re = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*:", re.MULTILINE)

    for path, text in sorted(files.items()):
        src = text or ""
        if path.endswith(".proto"):
            for svc_name, body in proto_svc_re.findall(src):
                for rpc_name in proto_rpc_re.findall(body):
                    key = ("GRPC", f"/{svc_name}/{rpc_name}")
                    if key not in seen:
                        seen.add(key)
                        ops.append({"method": "GRPC", "path": key[1], "required_params": [], "request_body_type": None, "file": path})
        elif path.endswith((".graphql", ".gql")):
            for root_type, body in gql_block_re.findall(src):
                for field_name in gql_field_re.findall(body):
                    key = ("GRAPHQL", f"/{root_type}/{field_name}")
                    if key not in seen:
                        seen.add(key)
                        ops.append({"method": "GRAPHQL", "path": key[1], "required_params": [], "request_body_type": None, "file": path})
    return ops


def _list_service_controller_files(
    installation_id: int,
    full_name: str,
    service: str,
    ref: str,
    scan_cache: Optional[RepoScanCache] = None,
) -> Optional[list[str]]:
    """List non-test, non-generated source & manifest files for a service at exact ref via GitHub Git Trees API."""
    def _fetch_tree_paths() -> Optional[list[str]]:
        try:
            from app.github.client import gh_get
            tree_resp = gh_get(installation_id, f"/repos/{full_name}/git/trees/{ref}", params={"recursive": "1"})
        except Exception:
            return None
        tree = tree_resp.get("tree") if isinstance(tree_resp, dict) else None
        if not isinstance(tree, list):
            return None
        return [str(item.get("path") or "") for item in tree if item.get("type") == "blob" and item.get("path")]

    if scan_cache is not None:
        sentinel: list[str] = []
        raw_paths = scan_cache.get_tree(full_name, ref, lambda: _fetch_tree_paths() or sentinel)
        if not raw_paths:
            return None
    else:
        raw_paths = _fetch_tree_paths()
        if raw_paths is None:
            return None

    prefix = "" if service in ("", ".") else f"{service}/"
    paths: list[str] = []
    for p in raw_paths:
        if prefix and not p.startswith(prefix):
            continue
        fname = p.rsplit("/", 1)[-1]
        if not (p.endswith(_MULTI_STACK_SOURCE_EXTS) or fname in _MULTI_STACK_MANIFEST_NAMES):
            continue
        norm_p = f"/{p}"
        if any(excl in norm_p for excl in ("/src/test/", "/tests/", "/__tests__/", "/target/", "/build/", "/generated/", "/node_modules/")):
            continue
        paths.append(p)
    return sorted(paths)


def _run_source_api_inventory_fallback(
    installation_id: int,
    full_name: str,
    service: str,
    base_branch: str,
    head_sha: str,
    base_sha: Optional[str] = None,
    scan_cache: Optional[RepoScanCache] = None,
) -> dict[str, Any]:
    """Fallback static multi-stack API inventory comparison using immutable base and head SHAs."""
    resolved_base_sha = base_sha or _resolve_commit_sha(installation_id, full_name, base_branch)
    if not resolved_base_sha or not head_sha:
        return {
            "spec_status": "missing",
            "api_changes": 0,
            "breaking_messages": [],
            "adapter_dependencies": [],
            "metadata": {
                "source_type": "unavailable",
                "controllers_examined": 0,
                "routes_discovered": 0,
                "breaking_changes_detected": 0,
                "unsupported_patterns": [],
                "base_ref": base_branch,
                "base_sha": resolved_base_sha,
                "head_sha": head_sha,
            },
            "limitations": [f"No OpenAPI specification found for '{service}', and immutable base SHA could not be resolved for '{base_branch}'."],
        }

    base_paths = _list_service_controller_files(installation_id, full_name, service, resolved_base_sha)
    head_paths = _list_service_controller_files(installation_id, full_name, service, head_sha)
    if base_paths is None or head_paths is None:
        return {
            "spec_status": "missing",
            "api_changes": 0,
            "breaking_messages": [],
            "adapter_dependencies": [],
            "metadata": {
                "source_type": "unavailable",
                "controllers_examined": 0,
                "routes_discovered": 0,
                "breaking_changes_detected": 0,
                "unsupported_patterns": [],
                "base_ref": base_branch,
                "base_sha": resolved_base_sha,
                "head_sha": head_sha,
            },
            "limitations": [f"No OpenAPI specification found for '{service}', and source tree listing failed."],
        }

    scan_truncated = len(base_paths) > MAX_SOURCE_FILES or len(head_paths) > MAX_SOURCE_FILES
    base_paths = base_paths[:MAX_SOURCE_FILES]
    head_paths = head_paths[:MAX_SOURCE_FILES]

    def _cached_fetch(p: str, ref_sha: str) -> Optional[str]:
        if scan_cache is not None:
            return scan_cache.get_file(full_name, ref_sha, p, lambda: fetch_file(installation_id, full_name, p, ref_sha))
        return fetch_file(installation_id, full_name, p, ref_sha)

    base_files: dict[str, str] = {}
    head_files: dict[str, str] = {}
    fetch_skipped = False
    for p in base_paths:
        txt = _cached_fetch(p, resolved_base_sha)
        if txt is not None:
            base_files[p] = txt
        else:
            fetch_skipped = True
    for p in head_paths:
        txt = _cached_fetch(p, head_sha)
        if txt is not None:
            head_files[p] = txt
        else:
            fetch_skipped = True

    head_match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(head_paths, file_contents=head_files, service_dir=service)
    base_match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(base_paths, file_contents=base_files, service_dir=service)
    adapter_id = head_match.adapter_id if head_match.adapter_id != "generic" else base_match.adapter_id

    adapter = DEFAULT_ADAPTER_REGISTRY.get_adapter(adapter_id)
    base_route_inv = adapter.extract_routes(base_files)
    head_route_inv = adapter.extract_routes(head_files)
    head_dep_ev = adapter.extract_dependencies(head_files, service)

    base_schema_ops = _extract_contract_schema_routes(base_files)
    head_schema_ops = _extract_contract_schema_routes(head_files)
    base_routes = list(base_route_inv.routes) + base_schema_ops
    head_routes = list(head_route_inv.routes) + head_schema_ops

    base_inv = {
        "controllers_examined": base_route_inv.controllers_examined + (1 if base_schema_ops else 0),
        "routes": base_routes,
        "route_count": len(base_routes),
        "unsupported_patterns": base_route_inv.unsupported_patterns,
    }
    head_inv = {
        "controllers_examined": head_route_inv.controllers_examined + (1 if head_schema_ops else 0),
        "routes": head_routes,
        "route_count": len(head_routes),
        "unsupported_patterns": head_route_inv.unsupported_patterns,
    }
    total_controllers = base_inv["controllers_examined"] + head_inv["controllers_examined"]
    total_routes = base_inv["route_count"] + head_inv["route_count"]
    diff = compare_api_inventories(base_inv, head_inv)
    if scan_truncated:
        diff["unsupported_patterns"].append(f"Source file scan cap ({MAX_SOURCE_FILES}) reached; coverage is partial")
    if fetch_skipped:
        diff["unsupported_patterns"].append("One or more source files could not be fetched; coverage is partial")

    if adapter_id == "generic" or (total_controllers == 0 and not diff["unsupported_patterns"]):
        return {
            "spec_status": "missing",
            "api_changes": 0,
            "breaking_messages": [],
            "adapter_dependencies": head_dep_ev.edges,
            "metadata": {
                "source_type": "generic_fallback" if adapter_id == "generic" else "unavailable",
                "adapter_id": adapter_id,
                "controllers_examined": 0,
                "routes_discovered": 0,
                "breaking_changes_detected": 0,
                "unsupported_patterns": diff["unsupported_patterns"],
                "base_ref": base_branch,
                "base_sha": resolved_base_sha,
                "head_sha": head_sha,
            },
            "limitations": [f"No OpenAPI specification or supported route controllers found for '{service}' (adapter={adapter_id})."],
        }

    partial = bool(diff["unsupported_patterns"]) or (total_controllers > 0 and total_routes == 0)
    spec_status = "source_inferred_partial" if partial else "source_inferred"
    source_type = "spring_boot_static_annotations" if adapter_id == "java_spring" else f"{adapter_id}_static_routes"
    limitations = [
        f"OpenAPI specification absent for '{service}'; used static {adapter.display_name} route inventory "
        "(cannot verify nested DTO/response-schema equivalence with full OpenAPI contracts)."
    ]
    if diff["unsupported_patterns"]:
        limitations.append(f"Unsupported/ambiguous routing patterns: {'; '.join(diff['unsupported_patterns'][:5])}")

    return {
        "spec_status": spec_status,
        "api_changes": diff["api_changes"],
        "breaking_messages": diff["breaking_messages"],
        "breaking_changes": diff["breaking_changes"],
        "adapter_dependencies": head_dep_ev.edges,
        "metadata": {
            "source_type": source_type,
            "adapter_id": adapter_id,
            "controllers_examined": max(base_inv["controllers_examined"], head_inv["controllers_examined"]),
            "routes_discovered": head_inv["route_count"],
            "base_routes_discovered": base_inv["route_count"],
            "breaking_changes_detected": diff["api_changes"],
            "unsupported_patterns": diff["unsupported_patterns"],
            "base_ref": base_branch,
            "base_sha": resolved_base_sha,
            "head_sha": head_sha,
        },
        "limitations": limitations,
    }


def _service_tokens_for_openapi(service: str) -> set[str]:
    """Derive normalized path/tag tokens for scoping a shared OpenAPI spec to a service."""
    leaf = service.strip("/").split("/")[-1].lower()
    tokens: set[str] = {leaf}
    for sep_base in (leaf, leaf.replace("_", "-")):
        tokens.add(sep_base)
        for suffix in ("_service", "-service", "_svc", "-svc", "_api", "-api"):
            if sep_base.endswith(suffix) and len(sep_base) > len(suffix):
                stem = sep_base[: -len(suffix)]
                tokens.add(stem)
                if not stem.endswith("s"):
                    tokens.add(f"{stem}s")
    return {t for t in tokens if t}


def _validate_and_scope_openapi_spec(
    raw_text: str,
    service: str,
    *,
    is_shared_root: bool,
) -> tuple[bool, Optional[str], dict[str, Any]]:
    """Validate OpenAPI/Swagger YAML/JSON and scope shared root specs to `service`."""
    try:
        doc = yaml.safe_load(raw_text)
    except Exception as exc:
        return False, None, {"valid": False, "reason": f"yaml_parse_error: {exc}"}

    if not isinstance(doc, dict):
        return False, None, {"valid": False, "reason": "not_a_mapping"}
    openapi_ver = str(doc.get("openapi") or "")
    swagger_ver = str(doc.get("swagger") or "")
    if not (openapi_ver.startswith("3.") or swagger_ver.startswith("2.")):
        return False, None, {"valid": False, "reason": "missing_openapi_or_swagger_version"}
    paths = doc.get("paths")
    if not isinstance(paths, dict):
        return False, None, {"valid": False, "reason": "missing_paths_object"}

    if not is_shared_root:
        return True, raw_text, {"valid": True, "scope": "service_local", "scoped_paths": len(paths)}

    tokens = _service_tokens_for_openapi(service)
    scoped_paths: dict[str, Any] = {}
    for route_path, path_item in paths.items():
        if not isinstance(route_path, str):
            continue
        segs = [s.lower() for s in route_path.strip("/").split("/") if s]
        # Match direct prefix (/orders, /order_service) or versioned prefix (/api/orders, /api/v1/orders)
        prefix_match = any(
            seg in tokens
            for seg in segs[:3]
            if seg not in ("api", "v1", "v2", "v3")
        )
        tag_match = False
        if isinstance(path_item, dict):
            for op in path_item.values():
                if isinstance(op, dict) and isinstance(op.get("tags"), list):
                    for tag in op["tags"]:
                        norm_tag = str(tag).strip().lower().replace(" ", "_").replace("-", "_")
                        if any(t.replace("-", "_") == norm_tag or t.replace("-", "_") in norm_tag for t in tokens):
                            tag_match = True
                            break
        if prefix_match or tag_match:
            scoped_paths[route_path] = path_item

    if not scoped_paths:
        return False, None, {"valid": True, "scope": "root_shared_unmatched", "scoped_paths": 0}

    scoped_doc = dict(doc)
    scoped_doc["paths"] = scoped_paths
    return True, yaml.safe_dump(scoped_doc, sort_keys=False), {
        "valid": True,
        "scope": "root_shared_scoped",
        "scoped_paths": len(scoped_paths),
    }


def _discover_openapi_specs(
    installation_id: int,
    full_name: str,
    service: str,
    base_branch: str,
    head_sha: str,
    scan_cache: Optional["RepoScanCache"] = None,
) -> dict[str, Any]:
    """Locate and fetch base/head OpenAPI spec (service-local priority, then scoped root fallback)."""
    def _fetch(path: str, ref: str) -> Optional[str]:
        if scan_cache is not None:
            return scan_cache.get_file(full_name, ref, path, lambda p=path, r=ref: fetch_file(installation_id, full_name, p, r))
        return fetch_file(installation_id, full_name, path, ref)

    candidate_groups = [
        ([(f"{service}/{rel}", False) for rel in OPENAPI_CANDIDATE_PATHS]),
        ([(rel, True) for rel in OPENAPI_CANDIDATE_PATHS]),
    ]
    for group in candidate_groups:
        for path, is_shared_root in group:
            try:
                old_raw = _fetch(path, base_branch)
                new_raw = _fetch(path, head_sha)
            except Exception as exc:
                return {
                    "selected_path": path,
                    "old_text": None,
                    "new_text": None,
                    "status": "fetch_error",
                    "spec_deleted": False,
                    "error": f"Failed to fetch '{path}': {exc}",
                }

            if old_raw is None and new_raw is None:
                continue

            old_ok, old_scoped, old_meta = (
                _validate_and_scope_openapi_spec(old_raw, service, is_shared_root=is_shared_root)
                if old_raw is not None
                else (False, None, {"reason": "missing"})
            )
            new_ok, new_scoped, new_meta = (
                _validate_and_scope_openapi_spec(new_raw, service, is_shared_root=is_shared_root)
                if new_raw is not None
                else (False, None, {"reason": "missing"})
            )

            # For a shared root spec, skip if neither revision maps any endpoints to this service
            if is_shared_root and not old_ok and not new_ok:
                continue

            if old_raw is not None and new_raw is None:
                return {
                    "selected_path": path,
                    "old_text": old_scoped or old_raw,
                    "new_text": None,
                    "status": "missing",
                    "spec_deleted": True,
                    "error": f"OpenAPI specification '{path}' was deleted in this PR.",
                }
            if old_raw is None and new_raw is not None:
                return {
                    "selected_path": path,
                    "old_text": None,
                    "new_text": new_scoped or new_raw,
                    "status": "missing",
                    "spec_deleted": False,
                    "error": f"OpenAPI specification '{path}' is new (missing in base branch '{base_branch}').",
                }
            if not old_ok or not new_ok:
                return {
                    "selected_path": path,
                    "old_text": None,
                    "new_text": None,
                    "status": "invalid",
                    "spec_deleted": False,
                    "error": f"OpenAPI specification '{path}' is invalid ({old_meta.get('reason') or new_meta.get('reason')}).",
                }
            return {
                "selected_path": path,
                "old_text": old_scoped,
                "new_text": new_scoped,
                "status": "available",
                "spec_deleted": False,
                "scope": new_meta.get("scope", "service_local"),
                "scoped_paths": new_meta.get("scoped_paths"),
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


def get_phase2_features(
    installation_id,
    full_name,
    service,
    repo_id,
    base_branch,
    head_sha,
    base_sha: Optional[str] = None,
    scan_cache: Optional["RepoScanCache"] = None,
):
    from app.core.provenance import make_provenance
    from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY

    limitations: list[str] = []

    # 1. OpenAPI specification discovery & comparison (with Spring Boot source inventory fallback)
    spec = _discover_openapi_specs(
        installation_id, full_name, service, base_branch, head_sha, scan_cache=scan_cache
    )
    api_metadata: dict[str, Any] = {
        "source_type": "openapi_verified" if spec["status"] == "available" else "unavailable",
        "controllers_examined": 0,
        "routes_discovered": 0,
        "breaking_changes_detected": 0,
        "unsupported_patterns": [],
        "base_ref": base_branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
    }
    breaking_changes: list[dict[str, str]] = []
    if spec["status"] == "available":
        diff_res = count_breaking_changes_detailed(spec["old_text"], spec["new_text"])
        spec_status = diff_res["status"]
        api_changes = diff_res["count"] if diff_res["count"] is not None else 0
        messages = diff_res["messages"]
        api_metadata["breaking_changes_detected"] = api_changes
        if diff_res["error"]:
            limitations.append(diff_res["error"])
    elif spec["status"] == "missing" and spec["selected_path"] is None:
        fb = _run_source_api_inventory_fallback(
            installation_id, full_name, service, base_branch, head_sha, base_sha=base_sha, scan_cache=scan_cache
        )
        spec_status = fb["spec_status"]
        api_changes = fb["api_changes"]
        messages = fb["breaking_messages"]
        breaking_changes = fb.get("breaking_changes", [])
        api_metadata = fb["metadata"]
        limitations.extend(fb["limitations"])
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
        installation_id, full_name, repo_id, ref=discovery_ref, persist=False, scan_cache=scan_cache
    )
    limitations.extend(discovery_res["limitations"])
    edge_evidence_map = {
        (e["consumer"], e["provider"]): e for e in discovery_res["edges"]
    }

    # Collect adapter-inferred source client dependencies separately (never as confirmed consumers)
    adapter_dependencies: list[dict[str, Any]] = []
    try:
        file_paths = _list_service_controller_files(
            installation_id, full_name, service, discovery_ref, scan_cache=scan_cache
        )
        if file_paths:
            match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(file_paths)
            adapter = DEFAULT_ADAPTER_REGISTRY.get_adapter(match.adapter_id)
            contents: dict[str, str] = {}
            for p in file_paths[:20]:
                c = (
                    scan_cache.get_file(full_name, discovery_ref, p, lambda path=p: fetch_file(installation_id, full_name, path, discovery_ref))
                    if scan_cache is not None
                    else fetch_file(installation_id, full_name, p, discovery_ref)
                )
                if c is not None:
                    contents[p] = c
            dep_ev = adapter.extract_dependencies(contents, service)
            for dep in dep_ev.edges:
                adapter_dependencies.append({
                    "consumer": dep.get("consumer", service),
                    "provider": dep.get("provider"),
                    "evidence_type": dep.get("evidence_type", "source_client_inferred"),
                    "raw_target": dep.get("raw_target"),
                    "source_file": dep.get("source_file"),
                })
    except Exception:
        pass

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

    api_source = (
        "openapi_diff"
        if spec_status in ("no_breaking_changes", "breaking_changes_found")
        else ("source_inferred" if spec_status == "source_inferred" else "unavailable")
    )
    api_method = (
        "oasdiff"
        if api_source == "openapi_diff"
        else str(api_metadata.get("extraction_method") or ("adapter_route_diff" if api_source == "source_inferred" else "none"))
    )
    dep_source = (
        "docker_compose"
        if discovery_res["status"] == "complete"
        else ("source_client_inferred" if adapter_dependencies else "unavailable")
    )
    feature_provenance = {
        "api_changes": make_provenance(
            "api_changes",
            api_changes if api_source != "unavailable" else None,
            source=api_source,
            method=api_method,
            status="complete" if api_source == "openapi_diff" else ("partial" if api_source == "source_inferred" else "unavailable"),
            is_static_proxy=(api_source == "source_inferred"),
            fallback_reason=None if api_source == "openapi_diff" else f"OpenAPI spec status: {spec_status}",
        ).to_dict(),
        "downstream_count": make_provenance(
            "downstream_count",
            downstream_count if discovery_res["status"] == "complete" else None,
            source=dep_source,
            method="manifest_dependency_graph" if discovery_res["status"] == "complete" else "adapter_client_scan",
            status="complete" if discovery_res["status"] == "complete" else "unavailable",
            is_static_proxy=(discovery_res["status"] != "complete"),
            fallback_reason=None if discovery_res["status"] == "complete" else f"Dependency discovery status: {discovery_res['status']}",
        ).to_dict(),
        "blast_radius": make_provenance(
            "blast_radius",
            blast_radius if evidence_complete else None,
            source="derived" if evidence_complete else api_source,
            method="api_changes_x_downstream_count",
            status="complete" if evidence_complete else ("partial" if spec_status == "source_inferred" else "unavailable"),
            is_static_proxy=(not evidence_complete),
            fallback_reason=None if evidence_complete else "Requires complete API and dependency discovery evidence",
        ).to_dict(),
    }

    return {
        "api_changes": api_changes,
        "downstream_count": downstream_count,
        "blast_radius": blast_radius,
        "breaking_messages": messages,
        "breaking_changes": breaking_changes,
        "downstream_services": graph["direct_consumers"],
        "direct_consumers": graph["direct_consumers"],
        "transitive_consumers": graph["transitive_consumers"],
        "direct_consumer_count": direct_count,
        "transitive_consumer_count": transitive_count,
        "confirmed_consumer_count": confirmed_count,
        "confirmed_endpoint_consumers": [],
        "selected_spec_path": spec["selected_path"],
        "spec_status": spec_status,
        "spec_deleted": spec["spec_deleted"],
        "api_evidence_metadata": api_metadata,
        "breaking_without_known_consumers": breaking_without_consumers,
        "dependency_evidence": {
            "discovery_status": discovery_res["status"],
            "relationships": graph["relationships"],
            "external_dependencies": discovery_res["external_dependencies"],
            "filtered_infrastructure": discovery_res["filtered_infrastructure"],
            "reconciled_removed": discovery_res["reconciled_removed"],
            "adapter_dependencies": adapter_dependencies,
        },
        "blast_radius_evidence_complete": evidence_complete,
        "blast_radius_note": (
            "blast_radius = api_changes * direct_consumer_count is a rough potential-impact proxy "
            "retained for ML compatibility; static config does not prove consumers call changed operations."
        ),
        "feature_provenance": feature_provenance,
        "limitations": limitations,
    }


# Explicit allowlist of server-controlled endpoint-consumer evidence producers.
# Empty until an endpoint-level consumer verifier is implemented; never trust client/generic hints.
TRUSTED_ENDPOINT_CONSUMER_SOURCES: frozenset[str] = frozenset()
_VALID_HTTP_METHODS: frozenset[str] = frozenset({"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"})


def evaluate_source_contract_guardrail(p2: dict[str, Any], p1: dict[str, Any], features: dict[str, Any]) -> dict[str, Any]:
    """Deterministic Phase 2 guardrail for source-inferred API inventories.

    Never calls the production ML scorer. Triggers HIGH_RISK only when:
      1. spec_status == 'source_inferred' (not partial)
      2. api_changes > 0 with structured breaking (method, path) items
      3. discovery_status == 'complete'
      4. Every entry in confirmed_endpoint_consumers is valid, verified=True, and from
         TRUSTED_ENDPOINT_CONSUMER_SOURCES with no conflicting provenance
      5. confirmed_consumer_count is a strict positive int == len(unique matching records).
    """
    from app.core.config import THRESHOLD, compute_advisory_coupling_index

    coupling_warning = compute_advisory_coupling_index(
        float(p1.get("commit_freq", 0.0) or 0.0),
        float(p1.get("co_deploy_rate", 0.0) or 0.0),
    ) > 0.5

    dep_status = (p2.get("dependency_evidence") or {}).get("discovery_status", "complete")
    raw_breaking = p2.get("breaking_changes") or []
    breaking_endpoints: set[tuple[str, str]] = set()
    if isinstance(raw_breaking, list):
        for item in raw_breaking:
            if isinstance(item, dict) and item.get("method") and item.get("path"):
                breaking_endpoints.add((
                    str(item["method"]).strip().upper(),
                    _normalize_route_path("", str(item["path"])),
                ))

    explicit_confirmed_cnt = p2.get("confirmed_consumer_count")
    raw_consumers = p2.get("confirmed_endpoint_consumers")

    count_valid = type(explicit_confirmed_cnt) is int and explicit_confirmed_cnt > 0
    evidence_valid = (
        count_valid
        and isinstance(raw_consumers, list)
        and len(raw_consumers) > 0
        and bool(breaking_endpoints)
        and bool(TRUSTED_ENDPOINT_CONSUMER_SOURCES)
    )

    seen_sources: dict[tuple[str, str, str], str] = {}
    if evidence_valid:
        for entry in raw_consumers:
            if not isinstance(entry, dict) or entry.get("verified") is not True:
                evidence_valid = False
                break
            raw_consumer = entry.get("consumer")
            raw_src = entry.get("source")
            raw_method = entry.get("method")
            raw_path = entry.get("path")
            if (
                not isinstance(raw_consumer, str) or not raw_consumer.strip()
                or not isinstance(raw_src, str) or not raw_src.strip()
                or not isinstance(raw_method, str) or not raw_method.strip()
                or not isinstance(raw_path, str) or not raw_path.strip()
            ):
                evidence_valid = False
                break
            src = raw_src.strip().lower()
            if src not in TRUSTED_ENDPOINT_CONSUMER_SOURCES:
                evidence_valid = False
                break
            method_norm = raw_method.strip().upper()
            if method_norm not in _VALID_HTTP_METHODS:
                evidence_valid = False
                break
            consumer_norm = raw_consumer.strip().lower()
            path_norm = _normalize_route_path("", raw_path)
            key = (consumer_norm, method_norm, path_norm)
            if key in seen_sources and seen_sources[key] != src:
                evidence_valid = False
                break
            seen_sources[key] = src

    matched_keys = (
        {k for k in seen_sources if (k[1], k[2]) in breaking_endpoints}
        if evidence_valid
        else set()
    )

    confirmed_ok = (
        evidence_valid
        and len(matched_keys) > 0
        and explicit_confirmed_cnt == len(matched_keys)
    )

    confirmed_break = (
        p2.get("spec_status") == "source_inferred"
        and int(p2.get("api_changes") or 0) > 0
        and dep_status == "complete"
        and confirmed_ok
    )
    if confirmed_break:
        return {
            "cscore": 98.0,
            "ml_cscore": None,
            "threshold": THRESHOLD,
            "decision": "HIGH_RISK",
            "ml_decision": None,
            "governance_overrides": ["phase2_source_contract_break_guardrail"],
            "coupling_warning": coupling_warning,
            "features": features,
        }
    return {
        "cscore": None,
        "ml_cscore": None,
        "threshold": THRESHOLD,
        "decision": "INCOMPLETE",
        "ml_decision": None,
        "governance_overrides": ["phase2_incomplete_spec_evidence"],
        "coupling_warning": coupling_warning,
        "features": features,
    }
