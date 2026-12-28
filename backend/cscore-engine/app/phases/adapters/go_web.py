"""Go (net/http, Gin, Echo, Chi) technology adapter."""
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

_GO_GIN_ECHO_RE = re.compile(r"\b\w+\.(GET|POST|PUT|PATCH|DELETE)\(\s*\"(/[^\"]*)\"")
_GO_HANDLEFUNC_RE = re.compile(r"\b\w+\.HandleFunc\(\s*\"(/[^\"]*)\"")
_GO_HTTP_CALL_RE = re.compile(r"(?:http\.(?:Get|Post|NewRequest|Do)\(|client\.Do\()")


class GoWebAdapter(TechAdapter):
    adapter_id = "go_web"
    display_name = "Go Microservice"
    language = "go"
    framework = "net-http-gin"

    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_mod = "go.mod" in names
        has_go = any(p.endswith(".go") for p in file_paths)
        if not (has_mod or has_go):
            return None
        ev = ["go.mod"] if has_mod else []
        if has_go:
            ev.append("go_sources")
        return AdapterMatch(
            adapter_id=self.adapter_id,
            language="go",
            framework=self.framework,
            confidence="high" if has_mod else "medium",
            evidence=ev,
            service_dir=service_dir,
        )

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        controllers = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".go"):
                continue
            src = text or ""
            g_hits = _GO_GIN_ECHO_RE.findall(src)
            h_hits = _GO_HANDLEFUNC_RE.findall(src)
            if g_hits or h_hits:
                controllers += 1
            for method, rpath in g_hits:
                key = (method.upper(), rpath)
                routes_map.setdefault(key, {"method": method.upper(), "path": rpath, "required_params": [], "request_body_type": None, "file": path})
            for rpath in h_hits:
                key = ("ANY", rpath)
                routes_map.setdefault(key, {"method": "ANY", "path": rpath, "required_params": [], "request_body_type": None, "file": path})
        ordered = [routes_map[k] for k in sorted(routes_map)]
        return RouteInventory(controllers_examined=controllers, routes=ordered, route_count=len(ordered), is_static_proxy=True)

    def extract_dependencies(
        self,
        files: dict[str, str],
        service_name: str,
        known_services: Optional[set[str]] = None,
    ) -> DependencyEvidence:
        edges: list[dict] = []
        external: list[dict] = []
        seen: set[str] = set()
        for path, text in sorted(files.items()):
            matched, ext = extract_http_service_refs(text, service_name, known_services=known_services)
            for tgt in matched:
                if tgt not in seen:
                    seen.add(tgt)
                    edges.append({"consumer": service_name, "provider": tgt, "evidence_type": "source_client_inferred", "file": path})
            external.extend(ext)
        return DependencyEvidence(edges=edges, external_dependencies=external)

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        call_sites: list[dict] = []
        for path, text in sorted(files.items()):
            if not path.endswith(".go"):
                continue
            hits = _GO_HTTP_CALL_RE.findall(text or "")
            if hits:
                call_sites.append({"file": path, "count": len(hits)})
        total = sum(c["count"] for c in call_sites)
        return StaticCallEvidence(
            sync_call_count_est=total,
            max_call_depth_est=2 if total > 0 else 1,
            call_sites=call_sites,
            is_static_proxy=True,
        )
