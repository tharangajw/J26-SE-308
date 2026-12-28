"""Technology adapter registry with safe isolation and generic fallback."""
from typing import Any, Optional

from app.core.provenance import FeatureProvenance, make_provenance
from app.phases.adapters.base import AdapterMatch, TechAdapter
from app.phases.adapters.dotnet import DotNetAdapter
from app.phases.adapters.extra_langs import PhpWebAdapter, RubyWebAdapter, RustWebAdapter
from app.phases.adapters.generic import GenericFallbackAdapter
from app.phases.adapters.go_web import GoWebAdapter
from app.phases.adapters.java_spring import JavaSpringAdapter
from app.phases.adapters.node_js import NodeJsAdapter
from app.phases.adapters.python_web import PythonWebAdapter


class AdapterRegistry:
    """Ordered registry of technology adapters with deterministic generic fallback."""

    def __init__(self, adapters: Optional[list[TechAdapter]] = None) -> None:
        self._adapters: list[TechAdapter] = list(
            adapters
            if adapters is not None
            else [
                JavaSpringAdapter(),
                NodeJsAdapter(),
                PythonWebAdapter(),
                GoWebAdapter(),
                DotNetAdapter(),
                PhpWebAdapter(),
                RubyWebAdapter(),
                RustWebAdapter(),
                GenericFallbackAdapter(),
            ]
        )
        self._by_id: dict[str, TechAdapter] = {a.adapter_id: a for a in self._adapters}

    def list_adapters(self) -> list[str]:
        return [a.adapter_id for a in self._adapters]

    def get_adapter(self, adapter_id: str) -> TechAdapter:
        if adapter_id not in self._by_id:
            raise KeyError(f"Unknown adapter_id: {adapter_id}")
        return self._by_id[adapter_id]

    def detect_adapter(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> AdapterMatch:
        """Return the highest-priority matching adapter (falling back to GenericFallbackAdapter)."""
        for adapter in self._adapters:
            try:
                match = adapter.detect(file_paths, file_contents=file_contents, service_dir=service_dir)
                if match is not None:
                    return match
            except Exception:
                continue
        return AdapterMatch(
            adapter_id="generic",
            language="unknown",
            framework="generic",
            confidence="low",
            evidence=["generic_fallback"],
            service_dir=service_dir,
        )

    def collect_static_evidence(
        self,
        *,
        service_name: str,
        file_paths: list[str],
        file_contents: dict[str, str],
        known_services: Optional[set[str]] = None,
        service_dir: str = ".",
    ) -> dict[str, Any]:
        """Run adapter detection and static extraction with per-collector error isolation."""
        match = self.detect_adapter(file_paths, file_contents=file_contents, service_dir=service_dir)
        adapter = self.get_adapter(match.adapter_id)
        limitations: list[str] = []

        try:
            routes = adapter.extract_routes(file_contents)
        except Exception as exc:
            from app.phases.adapters.base import RouteInventory
            routes = RouteInventory(unsupported_patterns=[f"Route extraction error: {exc}"])
            limitations.append(f"Route extraction failed for {adapter.adapter_id}: {exc}")

        try:
            deps = adapter.extract_dependencies(file_contents, service_name, known_services=known_services)
        except Exception as exc:
            from app.phases.adapters.base import DependencyEvidence
            deps = DependencyEvidence(limitations=[f"Dependency extraction error: {exc}"])
            limitations.append(f"Dependency extraction failed for {adapter.adapter_id}: {exc}")

        try:
            calls = adapter.extract_static_calls(file_contents)
        except Exception as exc:
            from app.phases.adapters.base import StaticCallEvidence
            calls = StaticCallEvidence()
            limitations.append(f"Static call extraction failed for {adapter.adapter_id}: {exc}")

        provenance: dict[str, FeatureProvenance] = {
            "static_sync_call_est": make_provenance(
                "static_sync_call_est",
                calls.sync_call_count_est,
                source="static_call_graph",
                method=f"{adapter.adapter_id}.extract_static_calls",
                status="partial",
                confidence="low",
                is_static_proxy=True,
                fallback_reason="Static call-site estimate; not equivalent to runtime OTel sync_call_count.",
            ),
            "static_call_depth_est": make_provenance(
                "static_call_depth_est",
                calls.max_call_depth_est,
                source="static_call_graph",
                method=f"{adapter.adapter_id}.extract_static_calls",
                status="partial",
                confidence="low",
                is_static_proxy=True,
                fallback_reason="Static call-depth estimate; not equivalent to runtime OTel max_call_depth.",
            ),
        }

        return {
            "match": match,
            "routes": routes,
            "dependencies": deps,
            "static_calls": calls,
            "provenance": {k: v.to_dict() for k, v in provenance.items()},
            "limitations": limitations,
        }


DEFAULT_ADAPTER_REGISTRY = AdapterRegistry()
