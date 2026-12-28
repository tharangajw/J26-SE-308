"""PHP, Ruby, and Rust universal technology adapters."""
import re
from typing import Optional

from app.phases.adapters.base import (
    AdapterMatch,
    DependencyEvidence,
    RouteInventory,
    StaticCallEvidence,
    TechAdapter,
    extract_http_service_refs,
)

_PHP_ROUTE_RE = re.compile(
    r"Route::(get|post|put|patch|delete)\(\s*['\"](/[^'\"]*)['\"]",
    re.IGNORECASE,
)
_RUBY_ROUTE_RE = re.compile(
    r"\b(get|post|put|patch|delete)\s+['\"](/[^'\"]*)['\"]",
    re.IGNORECASE,
)
_RUST_ACTIX_RE = re.compile(
    r"#\[(get|post|put|patch|delete)\(\s*\"(/[^\"]*)\"\s*\)\]",
    re.IGNORECASE,
)
_RUST_AXUM_RE = re.compile(
    r"\.route\(\s*\"(/[^\"]*)\"\s*,\s*(get|post|put|patch|delete)\(",
    re.IGNORECASE,
)


def _extract_common_deps(
    files: dict[str, str],
    service_name: str,
    known_services: Optional[set[str]],
    exts: tuple[str, ...],
) -> DependencyEvidence:
    edges_map: dict[tuple[str, str], dict] = {}
    ext_deps: list[dict[str, str]] = []
    for path, text in sorted(files.items()):
        if not path.endswith(exts):
            continue
        matched, external = extract_http_service_refs(text or "", service_name, known_services)
        for target in matched:
            edges_map[(service_name, target)] = {
                "consumer": service_name,
                "provider": target,
                "evidence_type": "source_client_inferred",
                "source_file": path,
            }
        ext_deps.extend(external)
    return DependencyEvidence(edges=list(edges_map.values()), external_dependencies=ext_deps)


class PhpWebAdapter(TechAdapter):
    adapter_id = "php_web"
    display_name = "PHP / Laravel / Symfony"
    language = "php"
    framework = "laravel-php"

    def detect(self, file_paths: list[str], file_contents: Optional[dict[str, str]] = None, service_dir: str = ".") -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_manifest = "composer.json" in names
        has_src = any(p.endswith(".php") for p in file_paths) or "artisan" in names
        if not (has_manifest or has_src):
            return None
        ev = [x for x in ("composer.json", "artisan") if x in names]
        if any(p.endswith(".php") for p in file_paths):
            ev.append("php_sources")
        return AdapterMatch(self.adapter_id, "php", self.framework, "high" if has_manifest else "medium", ev, service_dir)

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        ctrls = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".php"):
                continue
            hits = _PHP_ROUTE_RE.findall(text or "")
            if hits:
                ctrls += 1
            for m, rp in hits:
                routes_map.setdefault((m.upper(), rp), {"method": m.upper(), "path": rp, "required_params": [], "request_body_type": None, "file": path})
        ordered = [routes_map[k] for k in sorted(routes_map)]
        return RouteInventory(controllers_examined=ctrls, routes=ordered, route_count=len(ordered))

    def extract_dependencies(self, files: dict[str, str], service_name: str, known_services: Optional[set[str]] = None) -> DependencyEvidence:
        return _extract_common_deps(files, service_name, known_services, (".php", ".env", ".json"))

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        sites = [{"file": p, "pattern": "php_http_client"} for p, t in sorted(files.items()) if p.endswith(".php") and ("Http::" in (t or "") or "curl_exec" in (t or ""))]
        return StaticCallEvidence(sync_call_count_est=len(sites), max_call_depth_est=2 if sites else 1, call_sites=sites)


class RubyWebAdapter(TechAdapter):
    adapter_id = "ruby_web"
    display_name = "Ruby / Rails / Sinatra"
    language = "ruby"
    framework = "rails-sinatra"

    def detect(self, file_paths: list[str], file_contents: Optional[dict[str, str]] = None, service_dir: str = ".") -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_manifest = "Gemfile" in names
        has_src = any(p.endswith(".rb") for p in file_paths) or "config.ru" in names
        if not (has_manifest or has_src):
            return None
        ev = [x for x in ("Gemfile", "config.ru") if x in names]
        if any(p.endswith(".rb") for p in file_paths):
            ev.append("ruby_sources")
        return AdapterMatch(self.adapter_id, "ruby", self.framework, "high" if has_manifest else "medium", ev, service_dir)

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        ctrls = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".rb"):
                continue
            hits = _RUBY_ROUTE_RE.findall(text or "")
            if hits:
                ctrls += 1
            for m, rp in hits:
                routes_map.setdefault((m.upper(), rp), {"method": m.upper(), "path": rp, "required_params": [], "request_body_type": None, "file": path})
        ordered = [routes_map[k] for k in sorted(routes_map)]
        return RouteInventory(controllers_examined=ctrls, routes=ordered, route_count=len(ordered))

    def extract_dependencies(self, files: dict[str, str], service_name: str, known_services: Optional[set[str]] = None) -> DependencyEvidence:
        return _extract_common_deps(files, service_name, known_services, (".rb", ".yml", ".yaml"))

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        sites = [{"file": p, "pattern": "ruby_http_client"} for p, t in sorted(files.items()) if p.endswith(".rb") and ("Net::HTTP" in (t or "") or "Faraday." in (t or ""))]
        return StaticCallEvidence(sync_call_count_est=len(sites), max_call_depth_est=2 if sites else 1, call_sites=sites)


class RustWebAdapter(TechAdapter):
    adapter_id = "rust_web"
    display_name = "Rust / Actix / Axum"
    language = "rust"
    framework = "actix-axum"

    def detect(self, file_paths: list[str], file_contents: Optional[dict[str, str]] = None, service_dir: str = ".") -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_manifest = "Cargo.toml" in names
        has_src = any(p.endswith(".rs") for p in file_paths)
        if not (has_manifest or has_src):
            return None
        ev = ["Cargo.toml"] if has_manifest else []
        if has_src:
            ev.append("rust_sources")
        return AdapterMatch(self.adapter_id, "rust", self.framework, "high" if has_manifest else "medium", ev, service_dir)

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        ctrls = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".rs"):
                continue
            src = text or ""
            a_hits = _RUST_ACTIX_RE.findall(src)
            x_hits = _RUST_AXUM_RE.findall(src)
            if a_hits or x_hits:
                ctrls += 1
            for m, rp in a_hits:
                routes_map.setdefault((m.upper(), rp), {"method": m.upper(), "path": rp, "required_params": [], "request_body_type": None, "file": path})
            for rp, m in x_hits:
                routes_map.setdefault((m.upper(), rp), {"method": m.upper(), "path": rp, "required_params": [], "request_body_type": None, "file": path})
        ordered = [routes_map[k] for k in sorted(routes_map)]
        return RouteInventory(controllers_examined=ctrls, routes=ordered, route_count=len(ordered))

    def extract_dependencies(self, files: dict[str, str], service_name: str, known_services: Optional[set[str]] = None) -> DependencyEvidence:
        return _extract_common_deps(files, service_name, known_services, (".rs", ".toml"))

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        sites = [{"file": p, "pattern": "reqwest_client"} for p, t in sorted(files.items()) if p.endswith(".rs") and "reqwest::" in (t or "")]
        return StaticCallEvidence(sync_call_count_est=len(sites), max_call_depth_est=2 if sites else 1, call_sites=sites)
