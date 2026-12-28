"""Generic fallback adapter for unknown or unsupported technology stacks."""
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

_GENERIC_HTTP_CALL_RE = re.compile(r"\b(?:curl|http://|https://|grpc://)\b", re.IGNORECASE)


class GenericFallbackAdapter(TechAdapter):
    adapter_id = "generic"
    display_name = "Generic Fallback"
    language = "unknown"
    framework = "generic"

    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        return AdapterMatch(
            adapter_id=self.adapter_id,
            language="unknown",
            framework="generic",
            confidence="low",
            evidence=["generic_fallback"] + (["files_present"] if file_paths else []),
            service_dir=service_dir,
        )

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        return RouteInventory(
            controllers_examined=0,
            routes=[],
            route_count=0,
            unsupported_patterns=["Generic fallback adapter cannot extract framework-specific routes without OpenAPI."],
            is_static_proxy=True,
        )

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
                    edges.append({"consumer": service_name, "provider": tgt, "evidence_type": "generic_http_ref", "file": path})
            external.extend(ext)
        return DependencyEvidence(edges=edges, external_dependencies=external)

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        call_sites: list[dict] = []
        for path, text in sorted(files.items()):
            hits = _GENERIC_HTTP_CALL_RE.findall(text or "")
            if hits:
                call_sites.append({"file": path, "count": len(hits)})
        total = sum(c["count"] for c in call_sites)
        return StaticCallEvidence(
            sync_call_count_est=total,
            max_call_depth_est=2 if total > 0 else 1,
            call_sites=call_sites,
            is_static_proxy=True,
        )
