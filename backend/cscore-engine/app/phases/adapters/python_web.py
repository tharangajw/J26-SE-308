"""Python (FastAPI / Flask / Django) technology adapter."""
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

_FASTAPI_RE = re.compile(r"@\w+\.(get|post|put|patch|delete)\(\s*['\"](/[^'\"]*)['\"]", re.IGNORECASE)
_FLASK_RE = re.compile(r"@\w+\.route\(\s*['\"](/[^'\"]*)['\"](?:[^)]*methods\s*=\s*\[([^\]]+)\])?", re.IGNORECASE)
_PY_HTTP_CALL_RE = re.compile(r"(?:requests\.(?:get|post|put|patch|delete|request)|httpx\.(?:get|post|put|patch|delete|request|Client|AsyncClient)|urllib\.request\.urlopen)")


class PythonWebAdapter(TechAdapter):
    adapter_id = "python_web"
    display_name = "Python (FastAPI / Flask / Django)"
    language = "python"
    framework = "fastapi-flask"

    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_manifest = any(n in names for n in ("pyproject.toml", "requirements.txt", "Pipfile", "setup.py"))
        has_py = any(p.endswith(".py") for p in file_paths)
        if not (has_manifest or has_py):
            return None
        ev = [n for n in ("pyproject.toml", "requirements.txt", "Pipfile") if n in names]
        if has_py:
            ev.append("python_sources")
        return AdapterMatch(
            adapter_id=self.adapter_id,
            language="python",
            framework=self.framework,
            confidence="high" if has_manifest else "medium",
            evidence=ev,
            service_dir=service_dir,
        )

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        routes_map: dict[tuple[str, str], dict] = {}
        controllers = 0
        for path, text in sorted(files.items()):
            if not path.endswith(".py"):
                continue
            src = text or ""
            f_hits = _FASTAPI_RE.findall(src)
            fl_hits = _FLASK_RE.findall(src)
            if f_hits or fl_hits:
                controllers += 1
            for method, rpath in f_hits:
                key = (method.upper(), rpath)
                routes_map.setdefault(key, {"method": method.upper(), "path": rpath, "required_params": [], "request_body_type": None, "file": path})
            for rpath, methods_raw in fl_hits:
                methods = re.findall(r"['\"]([A-Za-z]+)['\"]", methods_raw) if methods_raw else ["GET"]
                for m in methods:
                    key = (m.upper(), rpath)
                    routes_map.setdefault(key, {"method": m.upper(), "path": rpath, "required_params": [], "request_body_type": None, "file": path})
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
            if not path.endswith(".py"):
                continue
            hits = _PY_HTTP_CALL_RE.findall(text or "")
            if hits:
                call_sites.append({"file": path, "count": len(hits)})
        total = sum(c["count"] for c in call_sites)
        return StaticCallEvidence(
            sync_call_count_est=total,
            max_call_depth_est=2 if total > 0 else 1,
            call_sites=call_sites,
            is_static_proxy=True,
        )
