""".NET / ASP.NET Core technology adapter."""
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

_CS_ATTR_RE = re.compile(r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\s*\"([^\"]*)\"\s*\))?\]", re.IGNORECASE)
_CS_MINIMAL_RE = re.compile(r"\bapp\.Map(Get|Post|Put|Patch|Delete)\(\s*\"(/[^\"]*)\"", re.IGNORECASE)
_CS_HTTP_CALL_RE = re.compile(r"(?:HttpClient|GetAsync|PostAsync|PutAsync|DeleteAsync|SendAsync)\b")


class DotNetAdapter(TechAdapter):
    adapter_id = "dotnet"
    display_name = ".NET / ASP.NET Core"
    language = "csharp"
    framework = "aspnet-core"

    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        has_proj = any(p.endswith((".csproj", ".sln")) for p in file_paths)
        has_cs = any(p.endswith(".cs") for p in file_paths)
        if not (has_proj or has_cs):
            return None
        ev = [".csproj/.sln"] if has_proj else []
        if has_cs:
            ev.append("csharp_sources")
        return AdapterMatch(
            adapter_id=self.adapter_id,
            language="csharp",
            framework=self.framework,
            confidence="high" if has_proj else "medium",
            evidence=ev,
            service_dir=service_dir,
        )

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        controllers = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".cs"):
                continue
            src = text or ""
            a_hits = _CS_ATTR_RE.findall(src)
            m_hits = _CS_MINIMAL_RE.findall(src)
            if a_hits or m_hits:
                controllers += 1
            for method, rpath in a_hits + m_hits:
                norm_p = "/" + (rpath or "").lstrip("/")
                key = (method.upper(), norm_p)
                routes_map.setdefault(key, {"method": method.upper(), "path": norm_p, "required_params": [], "request_body_type": None, "file": path})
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
            if not path.endswith(".cs"):
                continue
            hits = _CS_HTTP_CALL_RE.findall(text or "")
            if hits:
                call_sites.append({"file": path, "count": len(hits)})
        total = sum(c["count"] for c in call_sites)
        return StaticCallEvidence(
            sync_call_count_est=total,
            max_call_depth_est=2 if total > 0 else 1,
            call_sites=call_sites,
            is_static_proxy=True,
        )
