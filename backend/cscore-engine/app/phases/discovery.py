"""Phase 1 Service Discovery: evidence-based microservice identification.

Avoids assuming every top-level directory is a microservice. Distinguishes
independently deployable services from shared libraries, frontend packages,
and utility modules using Docker Compose definitions, build contexts, API
contracts, and multi-signal repository evidence. Cross-checks service_registry
entries against current repository paths without mutating the database.
"""
import base64
from typing import Any, Optional
import yaml

from app.core import db
from app.github.client import gh_get

# Directories that are never microservices (docs, CI, tests, infra, frontend, shared libs)
NON_SERVICE_DIRS = {
    ".git",
    ".github",
    ".gitlab",
    ".vscode",
    ".idea",
    "docs",
    "doc",
    "documentation",
    "tests",
    "test",
    "__tests__",
    "e2e",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "out",
    "target",
    "coverage",
    "scripts",
    "ci-cd-engine",
    "infra",
    "infrastructure",
    "k8s",
    "kubernetes",
    "helm",
    "charts",
    "terraform",
    "deployments",
    "deploy",
    "monitoring",
    "observability",
    "alloy-config.alloy",
    "config",
    "configs",
    "assets",
    "public",
    "static",
    "migrations",
    "vendor",
    "frontend",
    "client",
    "web",
    "ui",
    "shared",
    "common",
    "lib",
    "libs",
    "utils",
    "util",
    "shared-lib",
    "packages",
    "sdk",
    "cli",
    "tools",
}

API_CONTRACT_FILES = {"openapi.yaml", "openapi.yml", "swagger.yaml", "swagger.yml"}

APP_MANIFEST_FILES = {
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "Pipfile",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "go.mod",
    "Cargo.toml",
    "composer.json",
    "Gemfile",
}

COMPOSE_FILENAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")

INFRA_COMPOSE_SUFFIXES = ("-db", "-mongo", "-postgres", "-mysql", "-redis", "-kafka")
INFRA_COMPOSE_NAMES = {
    "postgres",
    "postgresql",
    "mysql",
    "mongodb",
    "mongo",
    "redis",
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
}


def is_non_service_dir(name: str) -> bool:
    """Return True if directory name is a known non-service, frontend, or shared utility folder."""
    lowered = name.lower()
    return name in NON_SERVICE_DIRS or lowered in NON_SERVICE_DIRS or lowered.startswith(".")


def _decode_github_content(item: dict) -> Optional[str]:
    content = item.get("content")
    if not content:
        return None
    try:
        return base64.b64decode(content).decode("utf-8", errors="replace")
    except Exception:
        return None


def _normalize_build_path(raw_path: str) -> Optional[str]:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    if not cleaned or cleaned == ".":
        return None
    return cleaned


def _extract_image_basename(image_ref: str) -> Optional[str]:
    """Extract normalized repository basename from a Docker image reference.

    Handles registry hostnames (with optional ports), namespaces, tags, and @sha256 digests:
      'springcommunity/spring-petclinic-visits-service' -> 'spring-petclinic-visits-service'
      'ghcr.io:5000/org/svc:latest@sha256:abc'          -> 'svc'
    """
    if not isinstance(image_ref, str):
        return None
    ref = image_ref.strip()
    if not ref:
        return None
    if "@" in ref:
        ref = ref.split("@", 1)[0]
    last_slash = ref.rfind("/")
    colon_idx = ref.find(":", last_slash + 1)
    if colon_idx != -1:
        ref = ref[:colon_idx]
    basename = ref.rsplit("/", 1)[-1].strip()
    return basename or None


def _parse_compose_services(compose_text: str) -> tuple[dict[str, Optional[str]], list[str], set[str]]:
    """Parse docker-compose YAML into ({service_name: build_path_or_none}, nested_warnings, image_basenames)."""
    try:
        data = yaml.safe_load(compose_text)
    except Exception:
        return {}, [], set()
    if not isinstance(data, dict):
        return {}, [], set()
    services = data.get("services")
    if not isinstance(services, dict):
        return {}, [], set()

    found: dict[str, Optional[str]] = {}
    nested_warnings: list[str] = []
    image_basenames: set[str] = set()
    for svc_name, cfg in services.items():
        if not isinstance(svc_name, str) or not isinstance(cfg, dict):
            continue
        build_cfg = cfg.get("build")
        build_path = None
        if isinstance(build_cfg, str):
            build_path = _normalize_build_path(build_cfg)
        elif isinstance(build_cfg, dict) and isinstance(build_cfg.get("context"), str):
            build_path = _normalize_build_path(build_cfg["context"])

        lower = svc_name.lower()
        is_infra = lower in INFRA_COMPOSE_NAMES or any(lower.endswith(s) for s in INFRA_COMPOSE_SUFFIXES)
        if is_infra and not build_path:
            continue
        if build_path and "/" in build_path:
            nested_warnings.append(
                f"Compose service '{svc_name}' uses nested build path '{build_path}' "
                "which is outside top-level directory discovery scope."
            )
        found[svc_name] = build_path
        img_name = _extract_image_basename(cfg.get("image"))
        if img_name and not is_infra:
            image_basenames.add(img_name)
    return found, nested_warnings, image_basenames


def discover_services(
    installation_id: int,
    full_name: str,
    ref: Optional[str] = None,
    repo_id: Optional[int] = None,
) -> dict[str, Any]:
    """Discover confirmed microservices in a repository using multiple evidence sources.

    - Generic manifests (package.json, requirements.txt) or a standalone Dockerfile
      alone are NOT sufficient to confirm a microservice.
    - Cross-checks SQLite service_registry against current repository paths without
      mutating or deleting registry records.
    """
    confirmed: set[str] = set()
    uncertain: set[str] = set()
    excluded: set[str] = set()
    repo_evidence: dict[str, list[str]] = {}
    registry_evidence: dict[str, list[str]] = {}
    stale_registry_services: list[str] = []
    limitations: list[str] = []

    def add_repo_evidence(svc: str, source: str):
        repo_evidence.setdefault(svc, [])
        if source not in repo_evidence[svc]:
            repo_evidence[svc].append(source)

    params = {"ref": ref} if ref else None

    # 1. Inspect top-level repository contents
    top_dirs: list[str] = []
    top_files: set[str] = set()
    api_ok = True
    try:
        entries = gh_get(installation_id, f"/repos/{full_name}/contents", params=params)
        if isinstance(entries, list):
            for entry in entries:
                etype = entry.get("type")
                name = entry.get("name", "")
                if not name:
                    continue
                if etype == "dir":
                    if is_non_service_dir(name):
                        excluded.add(name)
                    else:
                        top_dirs.append(name)
                elif etype == "file":
                    top_files.add(name)
        else:
            api_ok = False
            limitations.append("Unexpected GitHub contents response format for repository root.")
    except Exception as exc:
        api_ok = False
        limitations.append(f"Failed to list repository root contents: {exc}")

    # 2. Check Docker Compose evidence if present
    compose_services: dict[str, Optional[str]] = {}
    compose_image_basenames: set[str] = set()
    for compose_file in COMPOSE_FILENAMES:
        if top_files and compose_file not in top_files:
            continue
        try:
            item = gh_get(installation_id, f"/repos/{full_name}/contents/{compose_file}", params=params)
            if isinstance(item, dict):
                text = _decode_github_content(item)
                if text:
                    parsed, nested_warnings, img_basenames = _parse_compose_services(text)
                    compose_services.update(parsed)
                    compose_image_basenames.update(img_basenames)
                    limitations.extend(nested_warnings)
                    break
        except Exception:
            continue

    # Top-level directories explicitly referenced by Docker Compose (exact top-level match only)
    compose_top_dirs = {
        b for b in compose_services.values() if b and "/" not in b
    } | {
        svc for svc, b in compose_services.items() if b is None or "/" not in b
    }

    # 3. Read SQLite service_registry (read-only) and cross-check against current repo paths
    registry_services: set[str] = set()
    if repo_id is not None:
        try:
            for dep in db.get_all_dependencies(repo_id):
                if dep.get("consumer"):
                    registry_services.add(dep["consumer"])
                if dep.get("provider"):
                    registry_services.add(dep["provider"])
        except Exception as exc:
            limitations.append(f"Could not read service_registry: {exc}")

    if api_ok and registry_services:
        top_dir_set = set(top_dirs)
        for reg_svc in sorted(registry_services):
            if reg_svc not in top_dir_set and reg_svc not in excluded:
                stale_registry_services.append(reg_svc)
        if stale_registry_services:
            limitations.append(
                f"Ignored stale service_registry entries not present in repository: {', '.join(stale_registry_services)}"
            )

    # 4. Evaluate each non-excluded top-level directory
    for d in sorted(top_dirs):
        has_compose_key = d in compose_top_dirs
        has_compose_image = d in compose_image_basenames
        has_compose = has_compose_key or has_compose_image
        has_dockerfile = False
        has_api_contract = False
        manifests_found: list[str] = []

        if has_compose_key:
            add_repo_evidence(d, "docker-compose")
        if has_compose_image:
            add_repo_evidence(d, "docker-compose:image")
        if d in registry_services:
            registry_evidence.setdefault(d, []).append("service_registry")

        try:
            dir_entries = gh_get(installation_id, f"/repos/{full_name}/contents/{d}", params=params)
            if isinstance(dir_entries, list):
                filenames = {e.get("name", "") for e in dir_entries if e.get("type") == "file"}
                if "Dockerfile" in filenames:
                    has_dockerfile = True
                    add_repo_evidence(d, "Dockerfile")
                contracts = sorted(filenames & API_CONTRACT_FILES)
                if contracts:
                    has_api_contract = True
                    for c in contracts:
                        add_repo_evidence(d, f"contract:{c}")
                manifests_found = sorted(filenames & APP_MANIFEST_FILES)
                for m in manifests_found:
                    add_repo_evidence(d, f"manifest:{m}")
                if any(f.endswith(".csproj") for f in filenames):
                    manifests_found.append(".csproj")
                    add_repo_evidence(d, "manifest:.csproj")
        except Exception as exc:
            limitations.append(f"Could not inspect directory '{d}': {exc}")

        # Confirmation requires strong deployable-service evidence:
        # - Docker Compose entry, OR
        # - API contract (openapi/swagger) with Dockerfile or manifest, OR
        # - Both a Dockerfile AND an application manifest (deployable service)
        # Generic manifest alone, Dockerfile alone, or stale registry alone -> uncertain.
        has_manifest = len(manifests_found) > 0
        is_confirmed = (
            has_compose
            or (has_api_contract and (has_dockerfile or has_manifest))
            or (has_dockerfile and has_manifest)
        )
        if is_confirmed:
            confirmed.add(d)
        else:
            uncertain.add(d)

    if uncertain:
        limitations.append(
            f"Uncertain top-level directories lacking sufficient deployable-service evidence: {', '.join(sorted(uncertain))}"
        )

    if not api_ok and not confirmed:
        status = "unavailable"
    elif uncertain or not api_ok:
        status = "partial"
    else:
        status = "complete"

    return {
        "confirmed_services": sorted(confirmed),
        "uncertain_directories": sorted(uncertain),
        "excluded_directories": sorted(excluded),
        "evidence": repo_evidence,
        "registry_evidence": registry_evidence,
        "stale_registry_services": stale_registry_services,
        "discovery_status": status,
        "limitations": limitations,
    }
