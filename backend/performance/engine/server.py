"""
FastAPI Performance & Scalability Engine (:8000).
Provides dynamic Docker/Kubernetes service discovery, live JMeter load-test proxying,
Pandas 5s time-series preprocessing (/pipeline/process), Isolation Forest ML anomaly inference
(/predict), 5-component P-Score + 3-component S-Score evaluation (/pscore/evaluate, /sscore/evaluate),
cross-pillar maturity synthesis (/composite/multi-pillar), and CSV/JSON benchmark exports.
"""
import os
import re
import time
import io
import csv
import json
import socket
import asyncio
import logging
import threading
import urllib.request
import urllib.parse
import urllib.error
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import numpy as np
from isolation_forest import AnomalyDetectionService
from feature_normalizer import get_default_normalizer
from pipeline_engine import LiveTelemetryPipelineEngine
from pscore_engine import PScoreAndRecommendationEngine

logger = logging.getLogger(__name__)
SCORE_UPDATE_INTERVAL_SECONDS = max(
    5.0, float(os.environ.get("SCORE_UPDATE_INTERVAL_SECONDS", "60"))
)
_score_eval_lock = threading.Lock()
latest_scheduled_evaluation: Dict[str, Any] = {
    "evaluated_at": 0.0,
    "services": [],
    "result": None,
}


def _run_scheduled_score_evaluation() -> Optional[Dict[str, Any]]:
    """
    Runs the periodic 1-minute cluster evaluation computing both P-Score (5 components)
    and S-Score (3 components) plus combined 35% OP rollup, persisting history snapshots
    even when no dashboard client is actively polling.
    """
    with _score_eval_lock:
        try:
            services = discover_live_cluster_services()
            if not services:
                return None
            result = pscore_engine.evaluate_cluster_pscore(services, latest_telemetry)
            latest_scheduled_evaluation["evaluated_at"] = time.time()
            latest_scheduled_evaluation["services"] = list(services)
            latest_scheduled_evaluation["result"] = result
            return result
        except Exception:
            logger.exception("Scheduled 1-minute P-Score/S-Score evaluation failed")
            return None


async def _score_scheduler_loop(stop_event: asyncio.Event) -> None:
    # Allow telemetry-collector a brief moment to complete its initial scrape on startup
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=2.0)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        tick_start = time.monotonic()
        await asyncio.to_thread(_run_scheduled_score_evaluation)
        elapsed = time.monotonic() - tick_start
        wait_seconds = max(1.0, SCORE_UPDATE_INTERVAL_SECONDS - elapsed)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop_event = asyncio.Event()
    scheduler_task = asyncio.create_task(_score_scheduler_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Python Performance Efficiency Engine (ML Anomaly, Pandas Pipeline & Composite P-Score)",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

COLLECTOR_URL = os.environ.get("COLLECTOR_URL", "http://telemetry-collector:8787")
OBSERVABILITY_ENGINE_URL = os.environ.get(
    "OBSERVABILITY_ENGINE_URL", "http://observability-engine:8010"
).rstrip("/")
RESILIENCE_API_URL = os.environ.get(
    "RESILIENCE_API_URL", "http://resilience-api:3010"
).rstrip("/")
CSCORE_ENGINE_URL = os.environ.get(
    "CSCORE_ENGINE_URL", "http://cscore-engine:8003"
).rstrip("/")
DOCKER_SOCKET_PATH = os.environ.get("DOCKER_SOCKET_PATH", "/var/run/docker.sock")
KUBERNETES_URL = os.environ.get("KUBERNETES_URL", "").strip()

normalizer = get_default_normalizer()
detector = AnomalyDetectionService()
pipeline_engine = LiveTelemetryPipelineEngine(
    collector_url=COLLECTOR_URL, normalizer=normalizer
)
pscore_engine = PScoreAndRecommendationEngine(
    detector=detector, collector_url=COLLECTOR_URL, normalizer=normalizer
)

# Stores the most recent live telemetry vector pushed for each service (from JMeter or /predict)
latest_telemetry: Dict[str, Dict[str, Any]] = {}

# Sliding window of incoming JMeter HTTP request timestamps & measured latencies per service
request_windows: Dict[str, List[float]] = {}
traffic_sample_windows: Dict[str, List[Dict[str, Any]]] = {}

# Short-lived cache (1.5s TTL) for live collector snapshots during high-RPS JMeter runs
collector_snapshot_cache: Dict[str, Dict[str, Any]] = {}
SNAPSHOT_CACHE_TTL_SEC = 1.5

# Dynamic runtime service & port discovery caches (replaces hardcoded service/port maps)
service_catalog_cache: Dict[str, Any] = {"fetched_at": 0.0, "entries": []}
SERVICE_CATALOG_TTL_SEC = 3.0

resolved_target_base_cache: Dict[str, Dict[str, Any]] = {}
TARGET_BASE_CACHE_TTL_SEC = 10.0

INFRA_SERVICE_KEYWORDS = {
    "mongo",
    "pscore",
    "telemetry",
    "prometheus",
    "jaeger",
    "loki",
    "grafana",
    "cadvisor",
    "node-exporter",
    "alertmanager",
    "alloy",
}
GENERIC_SERVICE_TOKENS = {"service", "svc", "api", "app", "ms", "microservice"}


class InferenceRequest(BaseModel):
    service_id: str
    feature_vector: Optional[List[Any]] = None  # [cpu_utilization, memory_utilization, p95_latency_ratio, request_error_rate]
    features: Optional[Dict[str, Any]] = None   # Optional named feature dictionary (validated against schema order)
    feature_names: Optional[List[str]] = None   # Optional explicit order check
    schema_version: Optional[str] = None        # Optional schema version check against deployed model
    pod_uptime_sec: Optional[float] = 120.0


class ServiceNormalizationProfileRequest(BaseModel):
    cpu_limit_millicores: Optional[float] = None
    memory_limit_mb: Optional[float] = None
    latency_slo_ms: Optional[float] = None


def _singularize_token(token: str) -> str:
    t = token.lower().strip()
    if len(t) > 3 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 3 and (
        t.endswith("ses") or t.endswith("xes") or t.endswith("ches") or t.endswith("shes")
    ):
        return t[:-2]
    if len(t) > 2 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def _extract_core_tokens(name: str) -> List[str]:
    raw_tokens = [tok for tok in re.split(r"[^a-z0-9]+", name.lower()) if tok]
    # Drop trailing numeric replica indices (e.g. order-service-1 -> order-service)
    while len(raw_tokens) > 1 and raw_tokens[-1].isdigit():
        raw_tokens.pop()
    core = [_singularize_token(tok) for tok in raw_tokens if tok not in GENERIC_SERVICE_TOKENS]
    if core:
        return core
    return [_singularize_token(tok) for tok in raw_tokens]


def _normalize_identifier(name: str) -> str:
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", name.lower()) if tok]
    while len(tokens) > 1 and tokens[-1].isdigit():
        tokens.pop()
    return "".join(tokens)


def _decode_chunked_http_body(body: bytes) -> bytes:
    chunks = []
    remaining = body
    while remaining:
        idx = remaining.find(b"\r\n")
        if idx == -1:
            break
        size_str = remaining[:idx].split(b";")[0].strip()
        if not size_str:
            break
        size = int(size_str, 16)
        if size == 0:
            break
        chunks.append(remaining[idx + 2 : idx + 2 + size])
        remaining = remaining[idx + 2 + size + 2 :]
    return b"".join(chunks)


def _dedupe_preserve_order(items: List[Any]) -> List[Any]:
    seen = set()
    result = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _query_docker_containers(socket_path: str = DOCKER_SOCKET_PATH) -> List[Dict[str, Any]]:
    """
    Queries the local Docker Engine Unix socket (/containers/json) to dynamically discover
    running microservice containers, their compose service names, exposed ports, and IPs.
    """
    if not hasattr(socket, "AF_UNIX") or not os.path.exists(socket_path):
        return []
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        sock.connect(socket_path)
        sock.sendall(b"GET /containers/json HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        resp = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            resp += chunk
        sock.close()
        if b"\r\n\r\n" not in resp:
            return []
        header_bytes, body_bytes = resp.split(b"\r\n\r\n", 1)
        headers_lower = header_bytes.decode("latin-1", errors="ignore").lower()
        if "transfer-encoding: chunked" in headers_lower:
            body_bytes = _decode_chunked_http_body(body_bytes)
        containers = json.loads(body_bytes.decode("utf-8", errors="ignore"))
        if not isinstance(containers, list):
            return []
    except Exception:
        return []

    entries: List[Dict[str, Any]] = []
    for c in containers:
        if not isinstance(c, dict):
            continue
        names = c.get("Names") or []
        container_name = str(names[0]).lstrip("/") if names else ""
        if not container_name:
            continue

        labels = c.get("Labels") or {}
        project = str(labels.get("com.docker.compose.project") or "").strip()
        service_name = str(labels.get("com.docker.compose.service") or "").strip()

        if project and container_name.startswith(f"{project}-"):
            display_id = container_name[len(project) + 1 :]
        else:
            display_id = container_name.replace("rp-core-product-", "")

        if not service_name:
            service_name = re.sub(r"-\d+$", "", display_id)

        check_names = (container_name.lower(), display_id.lower(), service_name.lower())
        if any(
            kw in candidate
            for kw in INFRA_SERVICE_KEYWORDS
            for candidate in check_names
        ):
            continue

        private_ports: List[int] = []
        public_ports: List[int] = []
        for p in c.get("Ports") or []:
            if not isinstance(p, dict):
                continue
            port_type = str(p.get("Type") or "tcp").lower()
            if port_type != "tcp":
                continue
            priv = p.get("PrivatePort")
            pub = p.get("PublicPort")
            if isinstance(priv, int) and priv > 0:
                private_ports.append(priv)
            if isinstance(pub, int) and pub > 0:
                public_ports.append(pub)

        hosts: List[str] = [service_name, container_name, display_id]
        clean_display = re.sub(r"-\d+$", "", display_id)
        if clean_display:
            hosts.append(clean_display)

        networks = (c.get("NetworkSettings") or {}).get("Networks") or {}
        if isinstance(networks, dict):
            for net_info in networks.values():
                if not isinstance(net_info, dict):
                    continue
                for alias in net_info.get("Aliases") or []:
                    if isinstance(alias, str) and alias.strip():
                        hosts.append(alias.strip())
                ip_addr = str(net_info.get("IPAddress") or "").strip()
                if ip_addr:
                    hosts.append(ip_addr)

        route_raw = labels.get("pscore.route") or labels.get("pscore.routes") or ""
        route_aliases = [
            alias.strip().lower()
            for alias in str(route_raw).split(",")
            if alias.strip()
        ]

        entries.append(
            {
                "service_id": display_id,
                "service_name": service_name,
                "container_name": container_name,
                "hosts": _dedupe_preserve_order([h for h in hosts if h]),
                "private_ports": _dedupe_preserve_order(private_ports),
                "public_ports": _dedupe_preserve_order(public_ports),
                "route_aliases": _dedupe_preserve_order(route_aliases),
                "source": "docker",
            }
        )
    return entries


def _query_kubernetes_services() -> List[Dict[str, Any]]:
    """
    Optionally queries the Kubernetes API (/api/v1/services) when KUBERNETES_URL is configured
    so services & ClusterIP ports are discovered dynamically in K8s deployments without Docker.
    """
    base_url = KUBERNETES_URL.rstrip("/")
    if not base_url:
        return []
    try:
        req = urllib.request.Request(f"{base_url}/api/v1/services", method="GET")
        with urllib.request.urlopen(req, timeout=0.4) as resp:
            if resp.status != 200:
                return []
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return []

    ignored_ns = {"kube-system", "kube-public", "kube-node-lease"}
    entries: List[Dict[str, Any]] = []
    for item in (data or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        meta = item.get("metadata") or {}
        spec = item.get("spec") or {}
        name = str(meta.get("name") or "").strip()
        namespace = str(meta.get("namespace") or "default").strip()
        if not name or name == "kubernetes" or namespace in ignored_ns:
            continue
        if any(kw in name.lower() for kw in INFRA_SERVICE_KEYWORDS):
            continue

        ports: List[int] = []
        for p in spec.get("ports") or []:
            if isinstance(p, dict) and isinstance(p.get("port"), int) and p["port"] > 0:
                ports.append(p["port"])

        hosts = [f"{name}.{namespace}.svc.cluster.local", name]
        cluster_ip = str(spec.get("clusterIP") or "").strip()
        if cluster_ip and cluster_ip.lower() != "none":
            hosts.append(cluster_ip)

        labels = {**(meta.get("labels") or {}), **(meta.get("annotations") or {})}
        route_raw = labels.get("pscore.route") or labels.get("pscore.routes") or ""
        route_aliases = [
            alias.strip().lower()
            for alias in str(route_raw).split(",")
            if alias.strip()
        ]

        entries.append(
            {
                "service_id": name,
                "service_name": name,
                "container_name": f"{namespace}/{name}",
                "hosts": _dedupe_preserve_order(hosts),
                "private_ports": _dedupe_preserve_order(ports),
                "public_ports": [],
                "route_aliases": _dedupe_preserve_order(route_aliases),
                "source": "kubernetes",
            }
        )
    return entries


def _query_collector_discovered_services() -> List[str]:
    """
    Queries the Telemetry Collector for actively discovered/scraped application services.
    """
    found: List[str] = []
    for endpoint in ("/api/telemetry/discovered-services", "/health"):
        try:
            data = pscore_engine._fetch_json(endpoint, timeout=0.35)
            if not isinstance(data, dict):
                continue
            svcs = (
                data.get("applicationServices")
                or data.get("lastCollectedServices")
                or data.get("requestedServices")
                or data.get("services")
            )
            if isinstance(svcs, list):
                for s in svcs:
                    if isinstance(s, str) and s.strip():
                        found.append(s.strip())
            if found:
                break
        except Exception:
            continue
    return _dedupe_preserve_order(found)


def discover_live_service_catalog(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Builds a live, short-TTL cached catalog of active microservices and their real hosts/ports
    from Docker Engine, Kubernetes API, Telemetry Collector, and in-memory live telemetry.
    """
    now = time.time()
    if (
        not force_refresh
        and service_catalog_cache["entries"]
        and (now - service_catalog_cache["fetched_at"]) < SERVICE_CATALOG_TTL_SEC
    ):
        return service_catalog_cache["entries"]

    by_id: Dict[str, Dict[str, Any]] = {}

    for entry in _query_docker_containers() + _query_kubernetes_services():
        sid = entry["service_id"]
        if sid not in by_id:
            by_id[sid] = entry
        else:
            existing = by_id[sid]
            existing["hosts"] = _dedupe_preserve_order(existing["hosts"] + entry["hosts"])
            existing["private_ports"] = _dedupe_preserve_order(
                existing["private_ports"] + entry["private_ports"]
            )
            existing["public_ports"] = _dedupe_preserve_order(
                existing["public_ports"] + entry["public_ports"]
            )
            existing["route_aliases"] = _dedupe_preserve_order(
                existing["route_aliases"] + entry["route_aliases"]
            )

    for svc in _query_collector_discovered_services():
        if svc not in by_id:
            clean_name = re.sub(r"-\d+$", "", svc)
            by_id[svc] = {
                "service_id": svc,
                "service_name": clean_name or svc,
                "container_name": svc,
                "hosts": _dedupe_preserve_order([clean_name, svc]),
                "private_ports": [],
                "public_ports": [],
                "route_aliases": [],
                "source": "collector",
            }

    for svc in latest_telemetry.keys():
        if isinstance(svc, str) and svc.strip() and svc.strip() not in by_id:
            s = svc.strip()
            clean_name = re.sub(r"-\d+$", "", s)
            by_id[s] = {
                "service_id": s,
                "service_name": clean_name or s,
                "container_name": s,
                "hosts": _dedupe_preserve_order([clean_name, s]),
                "private_ports": [],
                "public_ports": [],
                "route_aliases": [],
                "source": "memory",
            }

    catalog = sorted(by_id.values(), key=lambda item: item["service_id"])
    service_catalog_cache["fetched_at"] = now
    service_catalog_cache["entries"] = catalog
    return catalog


def _match_catalog_entry(
    resource_or_service: str, catalog: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """
    Dynamically matches an incoming URL resource or service alias (e.g. 'orders', 'books',
    'users', 'gateway', 'order-service') to a live discovered microservice catalog entry.
    """
    raw = resource_or_service.lower().strip()
    if not raw or not catalog:
        return None

    # 1. Explicit container/K8s route alias label (e.g. pscore.route=orders)
    for entry in catalog:
        if raw in (entry.get("route_aliases") or []):
            return entry

    # 2. Exact match on service_id
    for entry in catalog:
        if entry["service_id"].lower() == raw:
            return entry

    # 3. Exact match on compose/k8s service_name or container_name
    for entry in catalog:
        if (
            entry["service_name"].lower() == raw
            or entry["container_name"].lower() == raw
        ):
            return entry

    # 4. Normalized match ignoring dashes/underscores and numeric replica suffixes
    raw_norm = _normalize_identifier(raw)
    if raw_norm:
        for entry in catalog:
            if (
                _normalize_identifier(entry["service_id"]) == raw_norm
                or _normalize_identifier(entry["service_name"]) == raw_norm
            ):
                return entry

    # 5. Core token / singularized stem match (e.g. 'orders' -> 'order-service-1', 'api-gateway' -> 'gateway-1')
    raw_core = _extract_core_tokens(raw)
    if raw_core:
        for entry in catalog:
            entry_cores = (
                _extract_core_tokens(entry["service_id"]),
                _extract_core_tokens(entry["service_name"]),
            )
            if raw_core in entry_cores:
                return entry

        # 6. Prefix match for single-token stems (e.g. 'pay' -> 'payment-service')
        if len(raw_core) == 1 and len(raw_core[0]) >= 3:
            stem = raw_core[0]
            for entry in catalog:
                tokens = _extract_core_tokens(entry["service_name"])
                if tokens and (tokens[0].startswith(stem) or stem.startswith(tokens[0])):
                    return entry

    return None


def resolve_service_id(resource: str) -> str:
    """
    Dynamically resolves a URL resource segment (e.g. 'orders', 'users', 'books') to the
    corresponding live cluster service_id at call time without any hardcoded map.
    """
    raw = resource.lower().strip()
    if not raw:
        return raw

    catalog = discover_live_service_catalog(force_refresh=False)
    matched = _match_catalog_entry(raw, catalog)
    if not matched:
        # Refresh once on cache miss in case a new container was just launched
        catalog = discover_live_service_catalog(force_refresh=True)
        matched = _match_catalog_entry(raw, catalog)

    return matched["service_id"] if matched else raw


def _build_candidate_target_bases(
    service_id: str, entry: Optional[Dict[str, Any]]
) -> List[str]:
    """
    Constructs ordered candidate base URLs using live discovered container/K8s hosts & ports.
    """
    candidates: List[str] = []
    if entry:
        hosts = entry.get("hosts") or []
        private_ports = entry.get("private_ports") or []
        public_ports = entry.get("public_ports") or []

        for port in private_ports:
            for host in hosts:
                candidates.append(f"http://{host}:{port}")

        for port in public_ports:
            candidates.append(f"http://host.docker.internal:{port}")
            candidates.append(f"http://localhost:{port}")

        if not private_ports and public_ports:
            for port in public_ports:
                for host in hosts:
                    candidates.append(f"http://{host}:{port}")

        if not private_ports and not public_ports:
            for host in hosts:
                candidates.append(f"http://{host}")
    else:
        clean_host = re.sub(r"-\d+$", "", service_id)
        if clean_host:
            candidates.append(f"http://{clean_host}")
        if service_id != clean_host:
            candidates.append(f"http://{service_id}")

    return _dedupe_preserve_order(candidates)


def _probe_url(url: str, timeout: float = 0.6) -> Optional[Dict[str, Any]]:
    start_t = time.perf_counter()
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            latency_ms = max(0.1, (time.perf_counter() - start_t) * 1000.0)
            return {
                "latency_ms": round(latency_ms, 2),
                "is_error": resp.status >= 500,
                "target_url": url,
            }
    except urllib.error.HTTPError as http_err:
        latency_ms = max(0.1, (time.perf_counter() - start_t) * 1000.0)
        # 4xx means the container responded; 5xx is a server error
        return {
            "latency_ms": round(latency_ms, 2),
            "is_error": http_err.code >= 500,
            "target_url": url,
        }
    except Exception:
        return None


# Forwards incoming HTTP traffic directly to the dynamically discovered microservice container,
# measuring actual network round-trip response time and detecting 5xx server failures.
def _probe_target_service(service_id: str, forward_path: str = "/") -> Optional[Dict[str, Any]]:
    """
    Forwards the incoming JMeter request to the live discovered microservice container
    using runtime host/port discovery (no hardcoded port hints), measuring real round-trip
    latency (ms) and HTTP error status.
    """
    now = time.time()
    cached_target = resolved_target_base_cache.get(service_id)
    if cached_target and (now - cached_target["resolved_at"]) < TARGET_BASE_CACHE_TTL_SEC:
        res = _probe_url(f"{cached_target['base_url']}{forward_path}")
        if res is not None:
            return res
        # Cached endpoint stopped responding (e.g. container restarted); refresh discovery
        resolved_target_base_cache.pop(service_id, None)
        catalog = discover_live_service_catalog(force_refresh=True)
    else:
        catalog = discover_live_service_catalog(force_refresh=False)

    entry = _match_catalog_entry(service_id, catalog)
    if entry is None:
        catalog = discover_live_service_catalog(force_refresh=True)
        entry = _match_catalog_entry(service_id, catalog)

    for base_url in _build_candidate_target_bases(service_id, entry):
        res = _probe_url(f"{base_url}{forward_path}")
        if res is not None:
            resolved_target_base_cache[service_id] = {
                "base_url": base_url,
                "resolved_at": now,
            }
            return res
    return None


# Fetches live container telemetry from the collector using a short 1.5s TTL cache
# to avoid socket exhaustion during intensive JMeter load tests.
def _get_live_service_snapshot(service_id: str, now: float) -> Dict[str, Any]:
    """
    Fetches real container metrics (CPU, Memory, P95 Latency, Loki Errors, K8s Uptime)
    from the Telemetry Collector with a 1.5s TTL cache to prevent socket exhaustion under JMeter load.
    """
    cached = collector_snapshot_cache.get(service_id)
    if cached and (now - cached["fetched_at"]) < SNAPSHOT_CACHE_TTL_SEC:
        return cached["snapshot"]

    encoded = urllib.parse.quote(service_id)
    snap_resp = pipeline_engine._fetch_json(f"/api/telemetry/snapshot?services={encoded}", timeout=1.5)
    snapshots = (snap_resp or {}).get("snapshots") or []

    target_snap: Dict[str, Any] = {}
    for s in snapshots:
        if s.get("serviceId") == service_id:
            target_snap = s
            break
    if not target_snap and snapshots:
        target_snap = snapshots[0]

    if target_snap:
        pipeline_engine.ingest_live_snapshot(target_snap)
        collector_snapshot_cache[service_id] = {"snapshot": target_snap, "fetched_at": now}

    return target_snap


# Ingests live traffic from load tests, calculates rolling 5-second RPS, aggregates
# measured latency percentiles, normalizes inputs, and runs real-time anomaly inference.
def record_live_traffic(
    service_id: str,
    uptime_sec: float = 120.0,
    forward_path: str = "/",
) -> Dict[str, Any]:
    now = time.time()
    cutoff = now - 5.0

    # 1. Maintain sliding window of request timestamps for real RPS
    window = request_windows.setdefault(service_id, [])
    window.append(now)
    window[:] = [t for t in window if t >= cutoff]
    observed_rps = len(window) / 5.0

    # 2. Forward probe to target microservice (if reachable) to measure real request latency & errors
    probe_result = _probe_target_service(service_id, forward_path)
    sample_win = traffic_sample_windows.setdefault(service_id, [])
    if probe_result is not None:
        sample_win.append({
            "ts": now,
            "latency_ms": probe_result["latency_ms"],
            "is_error": probe_result["is_error"],
        })
    sample_win[:] = [s for s in sample_win if s["ts"] >= cutoff]

    # 3. Fetch real CPU, Memory, P95 Latency, Request Counters, Limits & Uptime from Telemetry Collector
    snap = _get_live_service_snapshot(service_id, now)
    prom = snap.get("prometheus") or {}
    k8s = snap.get("k8s") or {}

    raw_cpu_m = float(prom.get("cpuUsageMillicores") or 0.0)
    raw_mem_mb = float(prom.get("memoryUsageMB") or 0.0)
    collector_p95_ms = float(prom.get("p95LatencyMs") or prom.get("avgResponseTimeMs") or 0.0)
    collector_rps = float(prom.get("rps") or 0.0)

    # Compute P95 latency & HTTP request error counts from live traffic samples
    if sample_win:
        latencies = [float(s["latency_ms"]) for s in sample_win]
        window_p95_ms = float(np.percentile(latencies, 95))
        effective_p95_ms = max(window_p95_ms, collector_p95_ms)
        window_failed_reqs = sum(1 for s in sample_win if s["is_error"])
        window_total_reqs = len(sample_win)
    else:
        effective_p95_ms = collector_p95_ms
        window_failed_reqs = 0
        window_total_reqs = 0

    effective_rps = max(observed_rps, collector_rps)

    real_uptime = float(k8s.get("uptimeSeconds") or 0.0)
    effective_uptime = real_uptime if real_uptime > 0 else uptime_sec

    # 4. Normalize via centralized FeatureNormalizer (per-service limits + latency SLO + request-based error rate)
    norm_res = normalizer.normalize_snapshot(
        service_id=service_id,
        snapshot=snap,
        extra_failed_requests=window_failed_reqs,
        extra_total_requests=window_total_reqs,
        p95_latency_override_ms=effective_p95_ms,
        decimals=4,
    )
    feature_vector = norm_res.feature_vector
    causal_vec = (
        pscore_engine.causal_calibrator.observe(
            service_id,
            cpu_norm=feature_vector[0],
            mem_norm=feature_vector[1],
            p95_ms=effective_p95_ms,
            p50_ms=float(prom.get("avgResponseTimeMs") or effective_p95_ms),
            uptime_sec=effective_uptime,
        )
        if norm_res.telemetry_complete and detector.has_causal_rolling_model
        else None
    )
    result = detector.predict(
        feature_vector,
        effective_uptime,
        record_for_training=norm_res.telemetry_complete,
        feature_names=normalizer.feature_order,
        schema_version=normalizer.schema_version,
        missing_features=norm_res.missing_features if not norm_res.telemetry_complete else None,
        causal_feature_vector=causal_vec,
    )
    result["service_id"] = service_id
    result["live_rps"] = round(effective_rps, 2)
    result["telemetryComplete"] = norm_res.telemetry_complete
    result["missingFeatures"] = list(norm_res.missing_features)
    result["normalizationProfile"] = norm_res.profile.to_dict()
    result["diagnostics"] = norm_res.diagnostics.to_dict()
    result["raw_metrics"] = {
        "cpuUsageMillicores": round(raw_cpu_m, 2),
        "memoryUsageMB": round(raw_mem_mb, 2),
        "p95LatencyMs": round(effective_p95_ms, 2),
        "failedRequests": round(norm_res.failed_requests, 4),
        "totalRequests": round(norm_res.total_requests, 4),
        "errorRate": norm_res.error_rate,
    }

    latest_telemetry[service_id] = {
        "service_id": service_id,
        "feature_vector": feature_vector,
        "pod_uptime_sec": effective_uptime,
        "prediction": result,
        "updated_at": now,
        "source": "traffic",
    }
    return result


# Health check endpoint returning runtime status, trained source, and empirical benchmark summary.
@app.get("/health")
def health_check():
    bench = detector.load_benchmark_report()
    summary = None
    if bench:
        primary = bench.get("deployedModelEvaluation") or bench.get("causalRollingEvaluation") or {}
        canonical_eval = bench.get("canonicalRollingEvaluation") or {}
        causal_eval = bench.get("causalRollingEvaluation") or {}
        summary = {
            "dataset": bench.get("dataset"),
            "promotedModel": bench.get("promotedModel"),
            "trainExperiments": bench.get("trainExperiments"),
            "testExperiments": bench.get("testExperiments"),
            "precision": primary.get("precision"),
            "recall": primary.get("recall"),
            "f1Score": primary.get("f1Score"),
            "rocAuc": primary.get("rocAuc"),
            "falsePositiveReductionPercent": primary.get("falsePositiveReductionPercent"),
            "causalFalsePositiveReductionPercent": causal_eval.get("falsePositiveReductionPercent"),
            "canonicalFalsePositiveReductionPercent": canonical_eval.get("falsePositiveReductionPercent"),
            "coldStartFilterAccuracyPercent": primary.get("coldStartFilterAccuracyPercent"),
            "causalRollingF1": causal_eval.get("f1Score"),
            "canonicalRollingF1": canonical_eval.get("f1Score"),
        }
    return {
        "status": "ONLINE",
        "model_trained": detector.is_trained,
        "model_source": detector.model_source,
        "promoted_model_type": detector.promoted_model_type,
        "causal_rolling_promoted": detector.has_causal_rolling_model,
        "schema_version": detector.schema_version,
        "loaded_artifact_schema_version": detector.loaded_artifact_schema_version,
        "schema_validated": detector.schema_validated,
        "schema_mismatch_reason": detector.schema_mismatch_reason,
        "schema_features": detector.schema_features,
        "trained_samples_count": max(detector.trained_samples_count, len(detector.real_training_samples)),
        "contamination": detector.contamination,
        "benchmark_summary": summary,
        "score_update_interval_sec": SCORE_UPDATE_INTERVAL_SECONDS,
        "last_scheduled_evaluation_at": latest_scheduled_evaluation.get("evaluated_at") or None,
        "engine": "Python 3.11 FastAPI (Isolation Forest + Pandas Pipeline + Composite P-Score)",
    }


@app.get("/model/benchmarks")
def get_model_benchmarks():
    report = detector.load_benchmark_report()
    if not report:
        return {
            "available": False,
            "model_source": detector.model_source,
            "message": "Run train_and_evaluate.py to generate empirical DeathStarBench evaluation metrics.",
        }
    return {"available": True, **report}


@app.get("/config/normalization")
def get_normalization_config():
    """Returns the centralized feature normalization formulas, defaults, and per-service SLO/limit profiles."""
    return normalizer.get_config_summary()


@app.post("/config/normalization/{service_id}")
def set_service_normalization_profile(
    service_id: str, req: ServiceNormalizationProfileRequest
):
    """Updates per-service CPU limit (m), Memory limit (MB), and P95 Latency SLO (ms) in the shared normalizer."""
    profile = normalizer.set_service_profile(
        service_id=service_id,
        cpu_limit_millicores=req.cpu_limit_millicores,
        memory_limit_mb=req.memory_limit_mb,
        latency_slo_ms=req.latency_slo_ms,
        source="api_config",
    )
    return {
        "status": "UPDATED",
        "serviceId": service_id,
        "profile": profile.to_dict(),
    }


# Direct ML inference endpoint accepting a validated 4D normalized vector or named feature dict
# and returning outlier classification, decision score, and dominant driver attributions.
@app.post("/predict")
def predict_anomaly(req: InferenceRequest):
    payload_input = req.features if req.features is not None else req.feature_vector
    if payload_input is None:
        raise HTTPException(
            status_code=400,
            detail="Either 'feature_vector' (4 floats) or 'features' (named feature dict) is required.",
        )

    uptime = req.pod_uptime_sec if req.pod_uptime_sec is not None else 120.0
    try:
        result = detector.predict(
            payload_input,
            uptime,
            feature_names=req.feature_names,
            schema_version=req.schema_version,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result["service_id"] = req.service_id

    if isinstance(payload_input, dict):
        stored_vec = [
            float(payload_input.get(name, payload_input.get(alias, 0.0)))
            for name, alias in zip(
                normalizer.feature_order,
                ["cpu_norm", "memory_norm", "latency_norm", "error_rate"],
            )
        ]
    else:
        stored_vec = [float(v) for v in payload_input]

    latest_telemetry[req.service_id] = {
        "service_id": req.service_id,
        "feature_vector": stored_vec,
        "pod_uptime_sec": uptime,
        "prediction": result,
        "updated_at": time.time(),
        "source": "predict",
    }
    return result


# Synthetic load test proxy endpoint routing incoming traffic to matching microservice handlers
# and computing dynamic request rates and latency distributions under load.
@app.get("/api/v1/{resource}")
@app.get("/api/v1/{resource}/{item_id}")
def handle_jmeter_service_traffic(
    resource: str, item_id: Optional[str] = None, uptime: float = 120.0
):
    service_id = resolve_service_id(resource)
    forward_path = f"/api/v1/{resource}/{item_id}" if item_id else f"/api/v1/{resource}"
    return record_live_traffic(service_id, uptime, forward_path=forward_path)


@app.get("/anomaly/evaluate/{service_id}")
def evaluate_service_anomaly(
    service_id: str,
    pod_uptime_sec: Optional[float] = Query(
        None, description="Optional uptime override (seconds) to preview 90s cold-start pre-filter without mutating state"
    ),
):
    """
    Single-Source-of-Truth anomaly evaluation for a microservice using the exact same
    FeatureNormalizer (per-service limits/SLO + HTTP request error rate, Loki logs separated)
    and Isolation Forest pipeline as /pscore/evaluate, without mutating latest_telemetry.
    """
    cluster_eval = pscore_engine.evaluate_cluster_pscore([service_id], latest_telemetry)
    svc_evals = cluster_eval.get("serviceEvaluations") or []
    svc_eval = next((e for e in svc_evals if e.get("serviceId") == service_id), svc_evals[0] if svc_evals else {})

    raw = svc_eval.get("rawMetrics") or {}
    sigs = svc_eval.get("signals") or {}
    norm_feats = svc_eval.get("normalizedFeatures") or {}
    profile = svc_eval.get("normalizationProfile") or normalizer.resolve_profile(service_id).to_dict()
    diagnostics = svc_eval.get("diagnostics") or {}

    vec = [
        float(norm_feats.get("cpuNorm", 0.0)),
        float(norm_feats.get("memoryNorm", 0.0)),
        float(norm_feats.get("latencyNorm", 0.0)),
        float(norm_feats.get("errorRate", 0.0)),
    ]
    effective_uptime = float(pod_uptime_sec) if pod_uptime_sec is not None else float(raw.get("uptimeSeconds") or 0.0)

    if pod_uptime_sec is not None:
        pred = detector.predict(
            vec,
            effective_uptime,
            record_for_training=False,
            feature_names=normalizer.feature_order,
            schema_version=normalizer.schema_version,
        )
        pred["service_id"] = service_id
    else:
        pred = {
            "service_id": service_id,
            "is_anomaly": bool(sigs.get("isAnomaly")),
            "anomaly_score": float(sigs.get("anomalyScore") or 0.0),
            "decision_function_score": float(sigs.get("decisionFunctionScore") or 0.0),
            "prefiltered": bool(sigs.get("prefiltered")),
            "reason": str(sigs.get("anomalyReason") or (
                "Startup noise suppressed by 90s Cao & Long pre-filter"
                if sigs.get("prefiltered")
                else "Anomaly detected by Isolation Forest"
                if sigs.get("isAnomaly")
                else "Within normal operational bounds"
            )),
            "status": svc_eval.get("mlInferenceStatus", "NORMAL"),
            "inference_mode": svc_eval.get("mlInferenceMode", "canonical_4d"),
            "feature_attributions": sigs.get("featureAttributions"),
        }

    return {
        "serviceId": service_id,
        "hasTelemetry": bool(svc_eval.get("hasTelemetry")),
        "schemaVersion": normalizer.schema_version,
        "prediction": pred,
        "rawMetrics": {
            "cpuMillicores": round(float(raw.get("cpuUsageMillicores") or 0.0), 2),
            "memoryMB": round(float(raw.get("memoryUsageMB") or 0.0), 2),
            "p95LatencyMs": round(float(raw.get("p95LatencyMs") or 0.0), 2),
            "errorCount": int(round(float(raw.get("failedRequests") or raw.get("errorCount") or 0))),
            "totalRequests": int(round(float(raw.get("totalRequests") or 0))),
            "httpErrorRate": round(float(raw.get("httpErrorRate") or vec[3]), 4),
            "lokiErrorLogs": int(diagnostics.get("lokiErrorLogs") or 0),
            "uptimeSeconds": round(effective_uptime, 1),
        },
        "normalizedFeatures": {
            "cpuNorm": round(vec[0], 4),
            "memoryNorm": round(vec[1], 4),
            "latencyNorm": round(vec[2], 4),
            "errorRate": round(vec[3], 4),
        },
        "normalizationProfile": profile,
        "diagnostics": diagnostics,
    }


# Returns the most recent cached telemetry features and inference results for a given service.
@app.get("/latest/{service_id}")
def get_latest_service_telemetry(service_id: str):
    now = time.time()
    entry = latest_telemetry.get(service_id)
    if entry:
        age = now - entry.get("updated_at", now)
        if entry.get("source") == "traffic" and age > 12.0:
            request_windows[service_id] = []
            traffic_sample_windows[service_id] = []
            del latest_telemetry[service_id]
        else:
            return entry
    return {"service_id": service_id, "feature_vector": None}


# Triggers the Pandas time-series pipeline to align, impute, and normalize container metrics.
@app.get("/pipeline/process")
def run_python_telemetry_pipeline(
    service_id: str = Query(..., description="Target microservice ID"),
    imputation: str = Query("linear_interpolation", description="Imputation strategy"),
):
    """
    Phase 2 Python Pandas + NumPy Data Pipeline:
    Aligns real container snapshots to a 5-second UTC grid, imputes missing scrape intervals,
    and outputs [0, 1] Min-Max normalized feature vectors.
    """
    return pipeline_engine.process_service_pipeline(service_id, imputation)


def _is_default_weights(
    custom_weights: Optional[Dict[str, float]],
    scalability_weights: Optional[Dict[str, float]],
) -> bool:
    if custom_weights:
        defaults = {
            "drift": 4.0 / 15.0,
            "fanout": 3.0 / 15.0,
            "throughput": 3.0 / 15.0,
            "resource": 2.0 / 15.0,
            "anomaly": 3.0 / 15.0,
        }
        if any(abs(float(custom_weights.get(k, v)) - v) > 1e-3 for k, v in defaults.items()):
            return False
    if scalability_weights:
        s_defaults = {
            "scalingResponsiveness": 7.0 / 20.0,
            "resourceElasticity": 6.0 / 20.0,
            "scalingStability": 7.0 / 20.0,
        }
        if any(abs(float(scalability_weights.get(k, v)) - v) > 1e-3 for k, v in s_defaults.items()):
            return False
    return True


def _get_cached_scheduled_evaluation(
    req_list: Optional[List[str]],
    explicit_services: bool,
    force: bool,
) -> Optional[Dict[str, Any]]:
    if force:
        return None
    cached_result = latest_scheduled_evaluation.get("result")
    cached_at = float(latest_scheduled_evaluation.get("evaluated_at") or 0.0)
    if not isinstance(cached_result, dict) or cached_at <= 0.0:
        return None
    if (
        float(cached_result.get("overallPScore") or 0.0) <= 0.0
        and float(cached_result.get("overallSScore") or 0.0) <= 0.0
    ):
        return None
    if (time.time() - cached_at) >= SCORE_UPDATE_INTERVAL_SECONDS:
        return None
    latest_override_ts = max(
        (float(entry.get("updated_at") or 0.0) for entry in latest_telemetry.values()),
        default=0.0,
    )
    if latest_override_ts > cached_at:
        return None
    if explicit_services and req_list is not None:
        cached_services = sorted(latest_scheduled_evaluation.get("services") or [])
        if sorted(req_list) != cached_services:
            return None
    return cached_result


# Computes cluster-wide 5-component P-Scores, 3-component S-Scores, AHP consistency, and optimization recommendations.
@app.get("/pscore/evaluate")
def evaluate_composite_pscore(
    services: Optional[str] = Query(
        None, description="Comma-separated list of services to evaluate"
    ),
    w_drift: float = Query(4.0 / 15.0, description="AHP weight for Historical Latency Drift (4% / 15%)"),
    w_fanout: float = Query(3.0 / 15.0, description="AHP weight for Call-Tree Fan-Out (3% / 15%)"),
    w_throughput: float = Query(3.0 / 15.0, description="AHP weight for Throughput Efficiency (3% / 15%)"),
    w_resource: float = Query(2.0 / 15.0, description="AHP weight for Resource Efficiency (2% / 15%)"),
    w_anomaly: float = Query(3.0 / 15.0, description="AHP weight for ML Anomaly Detection (3% / 15%)"),
    w_responsiveness: float = Query(7.0 / 20.0, description="S-Score weight for Scaling Responsiveness (7% / 20% = 35%)"),
    w_elasticity: float = Query(6.0 / 20.0, description="S-Score weight for Resource Elasticity (6% / 20% = 30%)"),
    w_stability: float = Query(7.0 / 20.0, description="S-Score weight for Scaling Stability (7% / 20% = 35%)"),
    a12: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Drift vs FanOut"),
    a13: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Drift vs Throughput"),
    a14: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Drift vs Resource"),
    a15: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Drift vs Anomaly"),
    a23: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: FanOut vs Throughput"),
    a24: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: FanOut vs Resource"),
    a25: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: FanOut vs Anomaly"),
    a34: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Throughput vs Resource"),
    a35: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Throughput vs Anomaly"),
    a45: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Resource vs Anomaly"),
    force: bool = Query(False, description="Force immediate re-evaluation instead of returning the 1-minute cached snapshot"),
):
    """
    Phase 4 & 5 Python 5-Component P-Score, 3-Component S-Score, AHP Validator, Apdex & Recommendation Engine:
    Computes P-Score (15% OP rubric) + S-Score (20% OP rubric) = 35% Operational Performance rollup,
    validates AHP Consistency Ratios (CR < 0.10), computes Apdex & Tail-Latency ratio,
    and generates closed-loop remediation projections.
    """
    explicit_services = bool(services and services.strip())
    req_list = (
        [s.strip() for s in services.split(",") if s.strip()]
        if explicit_services and services
        else discover_live_cluster_services()
    )
    custom_weights = {
        "drift": w_drift,
        "fanout": w_fanout,
        "throughput": w_throughput,
        "resource": w_resource,
        "anomaly": w_anomaly,
    }
    scalability_weights = {
        "scalingResponsiveness": w_responsiveness,
        "resourceElasticity": w_elasticity,
        "scalingStability": w_stability,
    }
    raw_pairs = {
        "a12": a12,
        "a13": a13,
        "a14": a14,
        "a15": a15,
        "a23": a23,
        "a24": a24,
        "a25": a25,
        "a34": a34,
        "a35": a35,
        "a45": a45,
    }
    pairwise_judgments = raw_pairs if any(v is not None for v in raw_pairs.values()) else None
    is_default = pairwise_judgments is None and _is_default_weights(custom_weights, scalability_weights)

    if is_default:
        cached = _get_cached_scheduled_evaluation(req_list, explicit_services, force)
        if cached is not None:
            return {
                **cached,
                "scoreUpdateIntervalSec": SCORE_UPDATE_INTERVAL_SECONDS,
                "cachedWithinMinuteWindow": True,
            }

    with _score_eval_lock:
        result = pscore_engine.evaluate_cluster_pscore(
            req_list,
            latest_telemetry,
            custom_weights,
            pairwise_judgments,
            scalability_weights=scalability_weights,
        )
        if is_default and req_list:
            latest_scheduled_evaluation["evaluated_at"] = time.time()
            latest_scheduled_evaluation["services"] = list(req_list)
            latest_scheduled_evaluation["result"] = result

    return {
        **result,
        "scoreUpdateIntervalSec": SCORE_UPDATE_INTERVAL_SECONDS,
        "cachedWithinMinuteWindow": False,
    }


# Dedicated S-Score (Scalability - 20% OP Rubric) evaluation endpoint
@app.get("/sscore/evaluate")
def evaluate_composite_sscore(
    services: Optional[str] = Query(
        None, description="Comma-separated list of services to evaluate"
    ),
    w_responsiveness: float = Query(7.0 / 20.0, description="Scaling Responsiveness weight (7/20 = 35%)"),
    w_elasticity: float = Query(6.0 / 20.0, description="Resource Elasticity weight (6/20 = 30%)"),
    w_stability: float = Query(7.0 / 20.0, description="Scaling Stability weight (7/20 = 35%)"),
    a12: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Responsiveness vs Elasticity"),
    a13: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Responsiveness vs Stability"),
    a23: Optional[float] = Query(None, description="Optional Saaty 1-9 pairwise: Elasticity vs Stability"),
    force: bool = Query(False, description="Force immediate re-evaluation instead of returning the 1-minute cached snapshot"),
):
    """
    Computes 3-component Scalability Score (S-Score) using the 20% Scalability Rubric:
      - Scaling Responsiveness (7.0 / 20.0 = 35%)
      - Resource Elasticity (6.0 / 20.0 = 30%)
      - Scaling Stability (7.0 / 20.0 = 35%)
    """
    explicit_services = bool(services and services.strip())
    req_list = (
        [s.strip() for s in services.split(",") if s.strip()]
        if explicit_services and services
        else discover_live_cluster_services()
    )
    scalability_weights = {
        "scalingResponsiveness": w_responsiveness,
        "resourceElasticity": w_elasticity,
        "scalingStability": w_stability,
    }
    raw_pairs = {"a12": a12, "a13": a13, "a23": a23}
    scalability_pairs = raw_pairs if any(v is not None for v in raw_pairs.values()) else None
    is_default = scalability_pairs is None and _is_default_weights(None, scalability_weights)

    full_eval = None
    served_from_cache = False
    if is_default:
        full_eval = _get_cached_scheduled_evaluation(req_list, explicit_services, force)
        if full_eval is not None:
            served_from_cache = True

    if full_eval is None:
        with _score_eval_lock:
            full_eval = pscore_engine.evaluate_cluster_pscore(
                req_list,
                latest_telemetry,
                scalability_weights=scalability_weights,
                scalability_pairwise_judgments=scalability_pairs,
            )
            if is_default and req_list:
                latest_scheduled_evaluation["evaluated_at"] = time.time()
                latest_scheduled_evaluation["services"] = list(req_list)
                latest_scheduled_evaluation["result"] = full_eval

    scalability_recs = [
        rec
        for rec in (full_eval.get("recommendations") or [])
        if str(rec.get("category", "")).startswith("SCALING_")
        or rec.get("category") == "RESOURCE_ELASTICITY"
    ]
    return {
        "engine": "Python 3.11 FastAPI 3-Component Scalability (S-Score) Engine",
        "evaluatedAt": full_eval.get("evaluatedAt"),
        "evaluationLatencyMs": full_eval.get("evaluationLatencyMs"),
        "scoreUpdateIntervalSec": SCORE_UPDATE_INTERVAL_SECONDS,
        "cachedWithinMinuteWindow": served_from_cache,
        "overallSScore": full_eval.get("overallSScore", 0.0),
        "overallPScore": full_eval.get("overallPScore", 0.0),
        "overallOpScore": full_eval.get("overallOpScore", 0.0),
        "scalabilityMaturityTier": full_eval.get("scalabilityMaturityTier"),
        "opRubricRollup": full_eval.get("opRubricRollup"),
        "scalabilityWeights": full_eval.get("scalabilityWeights"),
        "scalabilityAhpValidation": full_eval.get("scalabilityAhpValidation"),
        "clusterScalabilitySubScores": full_eval.get("clusterScalabilitySubScores"),
        "serviceEvaluations": [
            {
                "serviceId": svc.get("serviceId"),
                "hasTelemetry": svc.get("hasTelemetry"),
                "sScore": svc.get("sScore"),
                "pScore": svc.get("pScore"),
                "opScore": svc.get("opScore"),
                "scalabilityTier": svc.get("scalabilityTier"),
                "scalability": svc.get("scalability"),
                "opRubricRollup": svc.get("opRubricRollup"),
                "rawMetrics": svc.get("rawMetrics"),
            }
            for svc in (full_eval.get("serviceEvaluations") or [])
        ],
        "recommendations": scalability_recs,
    }


def discover_live_cluster_services() -> List[str]:
    """
    Cloud-Native Dynamic Service Discovery:
    Discovers all running microservices directly from the Docker Engine daemon socket,
    Kubernetes API (when configured), Telemetry Collector, and active telemetry registry
    without any hardcoded service names. Any newly launched container is picked up automatically.
    """
    catalog = discover_live_service_catalog(force_refresh=True)
    return sorted({entry["service_id"] for entry in catalog})


# Feature A: UI-Triggered Live Load Test Injector (strictly POST-only to prevent GET state mutation)
# Injects synthetic cluster load profiles (spike, startup warmup, or nominal baseline)
# directly into live telemetry states to trigger real-time anomaly detection and scoring.
@app.post("/loadtest/trigger")
def trigger_load_test(
    mode: str = Query("spike", description="Profile: spike, startup, nominal, or sequential"),
    services: Optional[str] = Query(None, description="Comma-separated target services"),
):
    if services:
        target_list = [s.strip() for s in services.split(",") if s.strip()]
    else:
        target_list = discover_live_cluster_services()

    if not target_list:
        return {
            "status": "WARNING",
            "mode": mode,
            "servicesUpdated": [],
            "message": "No active application microservices were detected in the cluster.",
            "results": {}
        }

    now = time.time()
    results = {}

    for svc in target_list:
        if mode == "spike":
            # 200 VU Traffic Spike Burst: severe CPU/RAM saturation & latency degradation
            vec = [0.94, 0.88, 0.92, 0.25]
            uptime = 180.0
        elif mode == "startup":
            # Pod Cold-Start (<90s): initialization spikes suppressed by Cao & Long filter
            vec = [0.92, 0.85, 0.55, 0.0]
            uptime = 42.0
        elif mode == "sequential":
            # Sequential N+1 DB Bottleneck: moderate CPU/RAM with prolonged latency
            vec = [0.35, 0.38, 0.72, 0.0]
            uptime = 210.0
        else:
            # Nominal Baseline: normal operational bounds
            vec = [0.18, 0.22, 0.10, 0.0]
            uptime = 240.0

        pred = detector.predict(vec, uptime, record_for_training=(mode != "spike"))
        pred["service_id"] = svc
        latest_telemetry[svc] = {
            "service_id": svc,
            "feature_vector": vec,
            "pod_uptime_sec": uptime,
            "prediction": pred,
            "updated_at": now,
            "source": f"ui-loadtest-{mode}",
        }
        results[svc] = pred

    return {
        "status": "SUCCESS",
        "mode": mode,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "servicesUpdated": target_list,
        "message": f"Successfully injected {mode.upper()} performance profile across {len(target_list)} services.",
        "results": results,
    }


# Returns dynamically discovered microservices currently active in the cluster without hardcoding.
@app.get("/cluster/services")
def get_cluster_services():
    catalog = discover_live_service_catalog(force_refresh=True)
    services = sorted({entry["service_id"] for entry in catalog})
    return {
        "status": "SUCCESS",
        "count": len(services),
        "services": services,
        "targets": [
            {
                "serviceId": entry["service_id"],
                "serviceName": entry["service_name"],
                "hosts": entry["hosts"],
                "privatePorts": entry["private_ports"],
                "publicPorts": entry["public_ports"],
                "routeAliases": entry["route_aliases"],
                "source": entry["source"],
            }
            for entry in catalog
        ],
    }


def _fetch_first_json_from_urls(
    candidate_urls: List[str], timeout: float = 0.8
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Tries candidate URLs in order and returns the first valid JSON dict plus its source URL."""
    for url in _dedupe_preserve_order([u for u in candidate_urls if u]):
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if isinstance(payload, dict):
                        return payload, url
        except Exception:
            continue
    return None, None


# Feature B: Live Cross-Pillar Multi-Dimension Maturity Aggregator
# Combines live Operational Performance OP-Score (P 15% + S 20% = 35%), Resilience (R-Score 25%),
# Observability (O-Score 25%), and CI/CD Architecture (C-Score 15%) into an enterprise maturity index.
@app.get("/composite/multi-pillar")
def get_multi_pillar_maturity(
    service_id: Optional[str] = Query(None, description="Target microservice ID"),
):
    if not service_id:
        active = discover_live_cluster_services()
        service_id = active[0] if active else "order-service-1"

    # 1. Compute Performance (P-Score, 15%), Scalability (S-Score, 20%) & Combined OP-Score (35%)
    cluster_eval = pscore_engine.evaluate_cluster_pscore([service_id], latest_telemetry)
    svc_evals = cluster_eval.get("serviceEvaluations") or []
    target_eval = svc_evals[0] if svc_evals else None
    op_live = bool(target_eval and target_eval.get("hasTelemetry"))

    if op_live and target_eval:
        p_score = float(target_eval.get("pScore", 0.0))
        s_score = float(target_eval.get("sScore", 0.0))
        op_score = float(target_eval.get("opScore", cluster_eval.get("overallOpScore", 0.0)))
    else:
        p_score = float(cluster_eval.get("overallPScore", 0.0))
        s_score = float(cluster_eval.get("overallSScore", 0.0))
        op_score = float(cluster_eval.get("overallOpScore", 0.0))

    # 2. Probe Observability Engine (Docker service first, then host/localhost fallbacks)
    o_score: Optional[float] = None
    o_live = False
    o_data, o_url = _fetch_first_json_from_urls(
        [
            f"{OBSERVABILITY_ENGINE_URL}/api/observability/telemetry",
            "http://observability-engine:8010/api/observability/telemetry",
            "http://host.docker.internal:18011/api/observability/telemetry",
            "http://localhost:8010/api/observability/telemetry",
            "http://localhost:18011/api/observability/telemetry",
        ],
        timeout=0.8,
    )
    if o_data:
        raw_o = (o_data.get("calculation") or {}).get("oScore")
        if raw_o is not None:
            o_score = round(max(0.0, min(100.0, float(raw_o))), 1)
            o_live = True

    # 3. Probe Resilience API (reads metrics.score from /api/resilience/score)
    r_score: Optional[float] = None
    r_live = False
    r_data, r_url = _fetch_first_json_from_urls(
        [
            f"{RESILIENCE_API_URL}/api/resilience/score",
            "http://resilience-api:3010/api/resilience/score",
            "http://host.docker.internal:3010/api/resilience/score",
            "http://localhost:3010/api/resilience/score",
        ],
        timeout=0.8,
    )
    if r_data:
        raw_r = (r_data.get("metrics") or {}).get("score")
        if raw_r is None:
            raw_r = r_data.get("score")
        if raw_r is not None:
            r_score = round(max(0.0, min(100.0, float(raw_r))), 1)
            r_live = True

    # 4. Probe C-Score Engine (/api/cicd/overview) and convert risk C-Score (0..100) to maturity (100 - risk)
    c_score: Optional[float] = None
    c_live = False
    c_raw_risk: Optional[float] = None
    c_data, c_url = _fetch_first_json_from_urls(
        [
            f"{CSCORE_ENGINE_URL}/api/cicd/overview",
            "http://cscore-engine:8003/api/cicd/overview",
            "http://host.docker.internal:8003/api/cicd/overview",
            "http://localhost:8003/api/cicd/overview",
        ],
        timeout=0.8,
    )
    if c_data:
        summary = c_data.get("summary") or {}
        total_evals = int(summary.get("totalEvaluations") or 0)
        if total_evals > 0:
            # Prefer service-specific C-Score runs when matching the requested service_id
            req_norm = _normalize_identifier(service_id)
            matching_risks = [
                float(run["cscore"])
                for run in (c_data.get("runs") or [])
                if isinstance(run, dict)
                and run.get("cscore") is not None
                and _normalize_identifier(str(run.get("service") or "")) == req_norm
            ]
            if matching_risks:
                c_raw_risk = round(sum(matching_risks) / len(matching_risks), 1)
            elif summary.get("avgCScore") is not None:
                c_raw_risk = round(float(summary["avgCScore"]), 1)

            if c_raw_risk is not None:
                c_score = round(max(0.0, min(100.0, 100.0 - c_raw_risk)), 1)
                c_live = True

    # 5. Live-Only Renormalized Weighted Aggregate: NEVER fabricate hardcoded 85/80/88 for offline pillars
    nominal_weights = {"pScore": 0.35, "rScore": 0.25, "oScore": 0.25, "cScore": 0.15}
    live_entries = {
        "pScore": op_score if op_live else None,
        "rScore": r_score if r_live else None,
        "oScore": o_score if o_live else None,
        "cScore": c_score if c_live else None,
    }
    offline_pillars = [k for k, v in live_entries.items() if v is None]
    live_weight_sum = sum(
        nominal_weights[k] for k, v in live_entries.items() if v is not None
    )

    effective_weights = {
        k: (round(nominal_weights[k] / live_weight_sum, 4) if (v is not None and live_weight_sum > 0.0) else 0.0)
        for k, v in live_entries.items()
    }
    if live_weight_sum > 0.0:
        composite: Optional[float] = round(
            sum(
                float(v) * (nominal_weights[k] / live_weight_sum)
                for k, v in live_entries.items()
                if v is not None
            ),
            1,
        )
        tier_obj = PScoreAndRecommendationEngine.map_score_to_tier(composite)
        tier_label = tier_obj["shortLabel"]
    else:
        composite = None
        tier_obj = None
        tier_label = "Unavailable (All Pillars Offline)"

    signals = (target_eval or {}).get("signals", {})
    return {
        "evaluationId": f"MULTI-PILLAR-{service_id}-{int(time.time())}",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "serviceId": service_id,
        "compositeMaturity": composite,
        "maturityTier": tier_label,
        "maturityTierDetail": tier_obj,
        "livePillarsCount": 4 - len(offline_pillars),
        "totalPillarsCount": 4,
        "offlinePillars": offline_pillars,
        "isPartialComposite": len(offline_pillars) > 0,
        "weightNormalization": "renormalized_over_live_pillars",
        "pillarScores": {
            "pScore": {
                "score": op_score if op_live else None,
                "performanceScore": p_score if op_live else None,
                "scalabilityScore": s_score if op_live else None,
                "opScore": op_score if op_live else None,
                "nominalWeight": nominal_weights["pScore"],
                "weight": effective_weights["pScore"],
                "weightedContribution": round(op_score * effective_weights["pScore"], 1) if op_live else 0.0,
                "isLive": op_live,
                "status": "LIVE" if op_live else "OFFLINE",
                "source": "Python FastAPI Operational Performance Engine (P 15% + S 20% = 35%)"
                if op_live
                else "No Active Service Telemetry (Excluded from Composite)",
            },
            "rScore": {
                "score": r_score,
                "nominalWeight": nominal_weights["rScore"],
                "weight": effective_weights["rScore"],
                "weightedContribution": round(r_score * effective_weights["rScore"], 1) if (r_live and r_score is not None) else 0.0,
                "isLive": r_live,
                "status": "LIVE" if r_live else "OFFLINE",
                "source": f"Node.js Resilience & Chaos Engine ({r_url})" if r_live else "Engine Offline (Excluded from Composite)",
            },
            "oScore": {
                "score": o_score,
                "nominalWeight": nominal_weights["oScore"],
                "weight": effective_weights["oScore"],
                "weightedContribution": round(o_score * effective_weights["oScore"], 1) if (o_live and o_score is not None) else 0.0,
                "isLive": o_live,
                "status": "LIVE" if o_live else "OFFLINE",
                "source": f"FastAPI Observability Engine ({o_url})" if o_live else "Engine Offline (Excluded from Composite)",
            },
            "cScore": {
                "score": c_score,
                "rawRiskScore": c_raw_risk,
                "nominalWeight": nominal_weights["cScore"],
                "weight": effective_weights["cScore"],
                "weightedContribution": round(c_score * effective_weights["cScore"], 1) if (c_live and c_score is not None) else 0.0,
                "isLive": c_live,
                "status": "LIVE" if c_live else "OFFLINE",
                "source": f"FastAPI C-Score CI/CD Engine ({c_url})" if c_live else "Engine Offline (Excluded from Composite)",
            },
        },
        "pScoreBreakdown": {
            "pScore": p_score,
            "driftScore": signals.get("driftScore", 0.0),
            "fanOutScore": signals.get("fanOutScore", 0.0),
            "throughputScore": signals.get("throughputScore", 0.0),
            "resourceScore": signals.get("resourceScore", 0.0),
            "anomalyScore": signals.get("anomalyScore", 0.0),
            "recommendationsCount": len(cluster_eval.get("recommendations", [])),
        },
        "sScoreBreakdown": {
            "sScore": s_score,
            "opScore": op_score,
            "scalingResponsivenessScore": signals.get("scalingResponsivenessScore", 0.0),
            "resourceElasticityScore": signals.get("resourceElasticityScore", 0.0),
            "scalingStabilityScore": signals.get("scalingStabilityScore", 0.0),
        },
    }


# Feature D: Research Evaluation Data Exporter (CSV / JSON Benchmark Dumps)
# Exports mathematical precision/recall benchmarks, AHP consistency ratios,
# and time-series telemetry data into downloadable CSV or JSON formats.
@app.get("/export/research-benchmarks")
def export_research_benchmarks(
    format: str = Query("json", description="Output format: json or csv"),
    services: Optional[str] = Query(None, description="Comma-separated services to evaluate"),
):
    req_list = (
        [s.strip() for s in services.split(",") if s.strip()] if services else None
    )
    eval_result = pscore_engine.evaluate_cluster_pscore(req_list, latest_telemetry)

    # Prefer persisted real DeathStarBench leak-free benchmark metrics when available;
    # NEVER fabricate hardcoded or synthetic 3-row fallback precision/recall/FPR numbers.
    saved_report = detector.load_benchmark_report()
    if saved_report and isinstance(saved_report.get("deployedModelEvaluation"), dict):
        dep = saved_report["deployedModelEvaluation"]
        bench_metrics = {
            "precision": dep.get("precision"),
            "recall": dep.get("recall"),
            "f1_score": dep.get("f1Score"),
            "roc_auc": dep.get("rocAuc"),
            "pr_auc": dep.get("prAuc"),
            "false_positive_reduction_percent": dep.get("falsePositiveReductionPercent"),
            "cold_start_filter_accuracy_percent": dep.get("coldStartFilterAccuracyPercent"),
            "source": saved_report.get("dataset", "DeathStarBench"),
        }
    else:
        bench_metrics = {
            "precision": None,
            "recall": None,
            "f1_score": None,
            "roc_auc": None,
            "pr_auc": None,
            "false_positive_reduction_percent": None,
            "cold_start_filter_accuracy_percent": None,
            "source": "unavailable (run train_and_evaluate.py)",
        }

    if format.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)

        # Write CSV Header
        writer.writerow([
            "Service_ID",
            "Evaluated_At",
            "P_Score",
            "S_Score",
            "OP_Score",
            "Maturity_Tier",
            "Drift_Score",
            "Live_P95_Latency_ms",
            "Historical_Baseline_ms",
            "FanOut_Score",
            "Max_Call_Depth",
            "Direct_FanOut_Count",
            "Throughput_Score",
            "Observed_RPS",
            "Baseline_RPS",
            "Resource_Score",
            "CPU_Per_Req_m",
            "Memory_Per_Req_MB",
            "Anomaly_Score",
            "Is_Anomaly",
            "Prefiltered",
            "Dominant_Driver",
            "Scaling_Responsiveness_Score",
            "Resource_Elasticity_Score",
            "Scaling_Stability_Score",
            "Pod_Replica_Count",
            "Pod_SpinUp_Lag_Sec",
            "HPA_Trigger_Events",
            "Tail_Latency_Ratio",
            "Apdex_Score",
            "AHP_Consistency_Ratio",
            "AHP_Is_Consistent",
            "Model_Precision",
            "Model_Recall",
            "Startup_FPR_Reduction_Pct",
        ])

        ahp = eval_result.get("ahpValidation", {})
        cr = ahp.get("consistencyRatioCR", 0.0)
        is_consistent = ahp.get("isConsistent", True)
        eval_time = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())

        for svc in eval_result.get("serviceEvaluations", []):
            sig = svc.get("signals", {})
            raw = svc.get("rawMetrics", {})
            apdex = svc.get("apdexAndTail", {})
            attr = sig.get("featureAttributions", {})

            writer.writerow([
                svc.get("serviceId", ""),
                eval_time,
                svc.get("pScore", 0.0),
                svc.get("sScore", 0.0),
                svc.get("opScore", 0.0),
                svc.get("maturityTier", {}).get("shortLabel", ""),
                sig.get("driftScore", 0.0),
                sig.get("liveP95LatencyMs", raw.get("p95LatencyMs", 0.0)),
                sig.get("historicalBaselineMs", 0.0),
                sig.get("fanOutScore", 0.0),
                sig.get("maxDependencyDepth", 1),
                sig.get("directFanOutCount", 0),
                sig.get("throughputScore", 0.0),
                sig.get("observedRps", raw.get("rps", 0.0)),
                sig.get("baselineRps", 0.0),
                sig.get("resourceScore", 0.0),
                sig.get("cpuPerRequestMillicores", 0.0),
                sig.get("memoryPerRequestMB", 0.0),
                sig.get("anomalyScore", 0.0),
                sig.get("isAnomaly", False),
                sig.get("prefiltered", False),
                attr.get("dominantDriver", "Normal"),
                sig.get("scalingResponsivenessScore", 0.0),
                sig.get("resourceElasticityScore", 0.0),
                sig.get("scalingStabilityScore", 0.0),
                raw.get("podReplicaCount", 1),
                raw.get("podSpinUpLagSec", 0.0),
                raw.get("hpaTriggerEvents", 0),
                apdex.get("tailLatencyRatio", 1.0),
                apdex.get("apdexScore", 1.0),
                cr,
                is_consistent,
                bench_metrics.get("precision") if bench_metrics.get("precision") is not None else "",
                bench_metrics.get("recall") if bench_metrics.get("recall") is not None else "",
                bench_metrics.get("false_positive_reduction_percent") if bench_metrics.get("false_positive_reduction_percent") is not None else "",
            ])

        csv_content = output.getvalue()
        return Response(
            content=csv_content,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="pscore_research_benchmarks.csv"'},
        )

    # Return structured JSON benchmark bundle
    return {
        "exportFormat": "JSON_RESEARCH_BENCHMARK_BUNDLE",
        "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "researchTitle": "Adaptive Microservice Quality & Maturity Evaluation Engine (P-Score)",
        "modelEvaluation": {
            "modelAlgorithm": "Isolation Forest (Unsupervised) + Cao & Long 90s Startup Filter",
            "modelSource": detector.model_source,
            "precision": bench_metrics.get("precision"),
            "recall": bench_metrics.get("recall"),
            "f1Score": bench_metrics.get("f1_score"),
            "rocAuc": bench_metrics.get("roc_auc"),
            "prAuc": bench_metrics.get("pr_auc"),
            "falsePositiveReductionPercent": bench_metrics.get("false_positive_reduction_percent"),
            "coldStartFilterAccuracyPercent": bench_metrics.get("cold_start_filter_accuracy_percent"),
            "benchmarkSource": bench_metrics.get("source"),
            "startupExclusionWindowSec": 90.0,
            "trainedSamplesCount": max(detector.trained_samples_count, len(detector.real_training_samples)),
            "empiricalBenchmarkReport": saved_report,
        },
        "ahpConsistencyAnalysis": eval_result.get("ahpValidation", {}),
        "scalabilityAhpConsistencyAnalysis": eval_result.get("scalabilityAhpValidation", {}),
        "clusterApdexAndTail": eval_result.get("clusterApdex", {}),
        "overallClusterPScore": eval_result.get("overallPScore", 0.0),
        "overallClusterSScore": eval_result.get("overallSScore", 0.0),
        "overallClusterOpScore": eval_result.get("overallOpScore", 0.0),
        "opRubricRollup": eval_result.get("opRubricRollup", {}),
        "clusterMaturityTier": eval_result.get("maturityTier", {}),
        "clusterScalabilityMaturityTier": eval_result.get("scalabilityMaturityTier", {}),
        "pScoreHistory": eval_result.get("pScoreHistory", []),
        "serviceEvaluations": eval_result.get("serviceEvaluations", []),
        "recommendations": eval_result.get("recommendations", []),
    }

