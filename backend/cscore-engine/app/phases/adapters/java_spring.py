"""Java / Spring Boot technology adapter (reuses phase2 Spring Boot inventory)."""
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

_SPRING_CALL_RE = re.compile(
    r"(?:RestTemplate|WebClient|@FeignClient|restTemplate\.(?:getFor|postFor|exchange|put|delete)|webClient\.(?:get|post|put|delete))"
)
_FEIGN_NAME_RE = re.compile(r"@FeignClient\s*\([^)]*(?:name|value)\s*=\s*\"([^\"]+)\"")


class JavaSpringAdapter(TechAdapter):
    adapter_id = "java_spring"
    display_name = "Java / Spring Boot"
    language = "java"
    framework = "spring-boot"

    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        names = {p.rsplit("/", 1)[-1] for p in file_paths}
        has_build = any(n in names for n in ("pom.xml", "build.gradle", "build.gradle.kts"))
        has_jvm_src = any(p.endswith((".java", ".kt")) for p in file_paths)
        if not (has_build or has_jvm_src):
            return None
        ev = [n for n in ("pom.xml", "build.gradle", "build.gradle.kts") if n in names]
        if has_jvm_src:
            ev.append("jvm_sources")
        return AdapterMatch(
            adapter_id=self.adapter_id,
            language="kotlin" if any(p.endswith(".kt") for p in file_paths) else "java",
            framework=self.framework,
            confidence="high" if has_build else "medium",
            evidence=ev,
            service_dir=service_dir,
        )

    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        from app.phases.phase2 import extract_spring_boot_api_inventory

        jvm_files = {p: txt for p, txt in files.items() if p.endswith((".java", ".kt"))}
        inv = extract_spring_boot_api_inventory(jvm_files)
        return RouteInventory(
            controllers_examined=inv["controllers_examined"],
            routes=inv["routes"],
            route_count=inv["route_count"],
            unsupported_patterns=inv["unsupported_patterns"],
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
        known = known_services or set()
        for path, text in sorted(files.items()):
            for m in _FEIGN_NAME_RE.finditer(text or ""):
                tgt = m.group(1).strip()
                if tgt in known and tgt != service_name and tgt not in seen:
                    seen.add(tgt)
                    edges.append({"consumer": service_name, "provider": tgt, "evidence_type": "source_client_inferred", "file": path})
            matched, ext = extract_http_service_refs(text, service_name, known_services=known)
            for tgt in matched:
                if tgt not in seen:
                    seen.add(tgt)
                    edges.append({"consumer": service_name, "provider": tgt, "evidence_type": "source_client_inferred", "file": path})
            external.extend(ext)
        return DependencyEvidence(edges=edges, external_dependencies=external)

    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        call_sites: list[dict] = []
        for path, text in sorted(files.items()):
            if not path.endswith((".java", ".kt")):
                continue
            hits = _SPRING_CALL_RE.findall(text or "")
            if hits:
                call_sites.append({"file": path, "count": len(hits)})
        total = sum(c["count"] for c in call_sites)
        return StaticCallEvidence(
            sync_call_count_est=total,
            max_call_depth_est=2 if total > 0 else 1,
            call_sites=call_sites,
            is_static_proxy=True,
        )
