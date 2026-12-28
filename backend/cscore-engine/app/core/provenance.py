"""Feature provenance, conflict-preserving precedence, and reusable repository scan cache."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any, Callable, Optional

# Deterministic source quality hierarchy (lower index = higher quality)
SOURCE_PRECEDENCE: tuple[str, ...] = (
    "runtime_otel",
    "prometheus_metrics",
    "openapi_verified",
    "kubernetes_api",
    "infra_declared",
    "probe_derived",
    "docker_container",
    "static_route_inventory",
    "source_inferred",
    "source_client_inferred",
    "static_call_graph",
    "git_history_proxy",
    "generic_fallback",
    "unavailable",
)
_PRECEDENCE_RANK: dict[str, int] = {src: idx for idx, src in enumerate(SOURCE_PRECEDENCE)}


@dataclass
class FeatureProvenance:
    """Explicit provenance record for one collected ML or reporting feature."""

    feature: str
    value: Optional[float | int]
    source: str
    method: str
    collected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "unavailable"  # complete | partial | unavailable | conflict
    confidence: str = "low"      # high | medium | low
    is_static_proxy: bool = False
    fallback_reason: Optional[str] = None
    conflicts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_provenance(
    feature: str,
    value: Optional[float | int],
    *,
    source: str,
    method: str,
    status: Optional[str] = None,
    confidence: Optional[str] = None,
    is_static_proxy: bool = False,
    fallback_reason: Optional[str] = None,
    conflicts: Optional[list[str]] = None,
) -> FeatureProvenance:
    """Construct a FeatureProvenance record without fabricating missing values."""
    resolved_status = status or ("unavailable" if value is None else "complete")
    if confidence is None:
        if value is None:
            resolved_conf = "low"
        elif source in ("runtime_otel", "prometheus_metrics", "openapi_verified", "openapi_diff", "kubernetes_api"):
            resolved_conf = "high"
        elif source in ("infra_declared", "docker_compose", "probe_derived", "docker_container", "static_route_inventory", "git_history_proxy"):
            resolved_conf = "medium"
        else:
            resolved_conf = "low"
    else:
        resolved_conf = confidence

    return FeatureProvenance(
        feature=feature,
        value=value,
        source=source if value is not None else "unavailable",
        method=method,
        status=resolved_status,
        confidence=resolved_conf,
        is_static_proxy=is_static_proxy,
        fallback_reason=fallback_reason,
        conflicts=list(conflicts or []),
    )


def resolve_feature_provenance(feature: str, candidates: list[FeatureProvenance]) -> FeatureProvenance:
    """Select the highest-precedence valid candidate deterministically and record any conflicts."""
    valid = [c for c in candidates if c.value is not None and c.source != "unavailable"]
    if not valid:
        reasons = [c.fallback_reason for c in candidates if c.fallback_reason]
        return make_provenance(
            feature,
            None,
            source="unavailable",
            method="precedence_resolver",
            status="unavailable",
            confidence="low",
            fallback_reason="; ".join(dict.fromkeys(reasons)) if reasons else "No valid evidence source produced a value.",
        )

    ordered = sorted(valid, key=lambda c: _PRECEDENCE_RANK.get(c.source, len(SOURCE_PRECEDENCE)))
    winner = ordered[0]
    conflicts: list[str] = list(winner.conflicts)
    for other in ordered[1:]:
        if other.value != winner.value:
            conflicts.append(f"{other.source}={other.value} != {winner.source}={winner.value}")

    return FeatureProvenance(
        feature=feature,
        value=winner.value,
        source=winner.source,
        method=winner.method,
        collected_at=winner.collected_at,
        status="conflict" if conflicts else winner.status,
        confidence=winner.confidence,
        is_static_proxy=winner.is_static_proxy,
        fallback_reason=winner.fallback_reason,
        conflicts=conflicts,
    )


class RepoScanCache:
    """Thread-safe per-run cache for repository trees and file contents."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._trees: dict[tuple[str, str], list[str]] = {}
        self._files: dict[tuple[str, str, str], Optional[str]] = {}

    def get_tree(self, full_name: str, ref: str, fetcher: Callable[[], list[str]]) -> list[str]:
        key = (full_name, ref)
        with self._lock:
            if key in self._trees:
                return list(self._trees[key])
        paths = list(fetcher() or [])
        with self._lock:
            self._trees[key] = paths
        return list(paths)

    def get_file(self, full_name: str, ref: str, path: str, fetcher: Callable[[], Optional[str]]) -> Optional[str]:
        key = (full_name, ref, path)
        with self._lock:
            if key in self._files:
                return self._files[key]
        content = fetcher()
        with self._lock:
            self._files[key] = content
        return content

    def clear(self) -> None:
        with self._lock:
            self._trees.clear()
            self._files.clear()
