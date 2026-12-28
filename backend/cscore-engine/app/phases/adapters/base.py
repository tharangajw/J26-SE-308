"""Base interfaces and data contracts for universal technology adapters."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import re
from typing import Any, Optional
from urllib.parse import urlparse

_HTTP_URL_RE = re.compile(r"https?://([A-Za-z0-9_.-]+)(?::\d+)?(?:/[^\s'\",;]*)?", re.IGNORECASE)


@dataclass
class AdapterMatch:
    adapter_id: str
    language: str
    framework: str
    confidence: str  # high | medium | low
    evidence: list[str] = field(default_factory=list)
    service_dir: str = "."


@dataclass
class RouteInventory:
    controllers_examined: int = 0
    routes: list[dict[str, Any]] = field(default_factory=list)
    route_count: int = 0
    unsupported_patterns: list[str] = field(default_factory=list)
    is_static_proxy: bool = True


@dataclass
class DependencyEvidence:
    edges: list[dict[str, Any]] = field(default_factory=list)
    external_dependencies: list[dict[str, str]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


@dataclass
class StaticCallEvidence:
    sync_call_count_est: int = 0
    max_call_depth_est: int = 1
    call_sites: list[dict[str, Any]] = field(default_factory=list)
    is_static_proxy: bool = True


def extract_http_service_refs(
    text: str,
    service_name: str,
    known_services: Optional[set[str]] = None,
) -> tuple[list[str], list[dict[str, str]]]:
    """Extract matched internal service targets and external URLs from source/config text."""
    matched: list[str] = []
    external: list[dict[str, str]] = []
    lookup = {s.lower(): s for s in (known_services or set())}
    for m in _HTTP_URL_RE.finditer(text or ""):
        url = m.group(0)
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host or host in ("localhost", "127.0.0.1", "0.0.0.0"):
            continue
        target = lookup.get(host)
        if target and target != service_name:
            if target not in matched:
                matched.append(target)
        elif host != service_name.lower():
            external.append({"consumer": service_name, "url": url, "host": host})
    return matched, external


class TechAdapter(ABC):
    """Abstract technology adapter for stack-independent static evidence extraction."""

    adapter_id: str = "base"
    display_name: str = "Base Adapter"
    language: str = "unknown"
    framework: str = "unknown"

    @abstractmethod
    def detect(
        self,
        file_paths: list[str],
        file_contents: Optional[dict[str, str]] = None,
        service_dir: str = ".",
    ) -> Optional[AdapterMatch]:
        """Return AdapterMatch if this stack is detected, else None."""

    @abstractmethod
    def extract_routes(self, files: dict[str, str]) -> RouteInventory:
        """Extract static HTTP/API route definitions from source files."""

    @abstractmethod
    def extract_dependencies(
        self,
        files: dict[str, str],
        service_name: str,
        known_services: Optional[set[str]] = None,
    ) -> DependencyEvidence:
        """Extract service-to-service client dependencies from source/config files."""

    @abstractmethod
    def extract_static_calls(self, files: dict[str, str]) -> StaticCallEvidence:
        """Extract static synchronous outbound call estimates (clearly marked is_static_proxy=True)."""
