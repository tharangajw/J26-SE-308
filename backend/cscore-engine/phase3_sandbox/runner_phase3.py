"""Dockerfile-less Phase 3 Runner Using Ephemeral KinD Kubernetes & Paketo Buildpacks.

Executes on an ephemeral GitHub-hosted Ubuntu Actions runner (Python 3.12 stdlib only):
  1. Verifies exact checked-out commit SHA against expected PR head SHA.
  2. Detects technology & port from repository files (no Dockerfile generation).
  3. Builds container image via Cloud Native Buildpacks (Paketo) with OTel enabled.
  4. Loads image into an ephemeral KinD Kubernetes cluster and deploys controlled
     non-privileged manifests alongside an OTel Collector (http/protobuf).
  5. Probes HTTP endpoints, samples time-series CPU/memory, collects actual Kubernetes
     containerStatuses[].restartCount, and extracts real OTLP spans.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any, Optional

SCHEMA_VERSION = "1.0"
ADAPTER_VERSION = "2.0.0"
PAKETO_BUILDER = "paketobuildpacks/builder-jammy-base"
OTEL_COLLECTOR_IMAGE = "otel/opentelemetry-collector-contrib:0.98.0"

_SECRET_ENV_PREFIXES = ("GITHUB_", "ACTIONS_", "RUNNER_", "CSCORE_CENTRAL_", "AWS_", "AZURE_")
_SECRET_ENV_EXACT = {"GH_TOKEN", "GITHUB_TOKEN", "NPM_TOKEN", "PYPI_TOKEN", "NUGET_API_KEY"}


@dataclass(frozen=True)
class TechAdapter:
    name: str
    port: int
    health_paths: tuple[str, ...]
    buildpack_env: dict[str, str]
    otel_supported: bool = True
    otel_unsupported_reason: Optional[str] = None


def sanitize_k8s_name(raw_name: str, *, max_len: int = 63) -> str:
    """Convert any repository/service path (e.g. 'services/order_service') into a deterministic DNS-1123 label."""
    raw = str(raw_name or "").strip()
    cleaned = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned) or "cscore-svc"
    if len(cleaned) <= max_len and cleaned == raw.lower():
        return cleaned
    # Append deterministic 6-char hash suffix when normalized or truncated to avoid collisions
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
    stem = cleaned[: max(1, max_len - 7)].rstrip("-") or "svc"
    return f"{stem}-{digest}"


def _scrubbed_env(extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Return a clean environment without GitHub/CI secrets for untrusted PR builds."""
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        if k in _SECRET_ENV_EXACT or any(k.startswith(p) for p in _SECRET_ENV_PREFIXES):
            continue
        clean[k] = v
    if extra:
        clean.update(extra)
    return clean


def detect_service_port(service_dir: Path, default_port: int = 8080) -> int:
    """Detect configured listening port from repo files without blindly assuming 8080."""
    for cfg_name in ("application.properties", "application.yml", "application.yaml"):
        for p in service_dir.rglob(cfg_name):
            if "target" in p.parts or "build" in p.parts:
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"(?:server\.port\s*[:=]\s*|port:\s*)(\d{2,5})", txt)
            if m:
                return int(m.group(1))
    launch = service_dir / "Properties" / "launchSettings.json"
    if launch.is_file():
        m = re.search(r"http://[^:]+:(\d{2,5})", launch.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return int(m.group(1))
    return default_port


def detect_java_readiness_path(service_dir: Path) -> str:
    """Select HTTP readiness path from Spring Boot configuration without assuming Actuator."""
    pom_path = service_dir / "pom.xml"
    gradle_paths = [service_dir / "build.gradle", service_dir / "build.gradle.kts"]
    build_text = ""
    if pom_path.is_file():
        build_text = pom_path.read_text(encoding="utf-8", errors="ignore")
    else:
        for gp in gradle_paths:
            if gp.is_file():
                build_text = gp.read_text(encoding="utf-8", errors="ignore")
                break
    if "spring-boot-starter-actuator" in build_text:
        disabled = False
        for cfg_name in ("application.yml", "application.yaml", "application.properties"):
            for p in service_dir.rglob(cfg_name):
                if "target" in p.parts or "build" in p.parts:
                    continue
                low = p.read_text(encoding="utf-8", errors="ignore").lower()
                if (
                    "management.endpoint.health.enabled: false" in low
                    or "management.endpoint.health.enabled=false" in low
                    or "management.endpoints.enabled-by-default: false" in low
                    or "management.endpoints.enabled-by-default=false" in low
                ):
                    disabled = True
        if not disabled:
            return "/actuator/health"
    return "/"


def detect_technology(service_dir: Path, service_name: str = "", workspace_root: Optional[Path] = None) -> Optional[TechAdapter]:
    """Detect technology and Paketo build configuration; return None if unsupported/ambiguous."""
    if not service_dir.is_dir():
        return None
    port = detect_service_port(service_dir)

    # 1. Java: Maven or Gradle
    if (service_dir / "pom.xml").is_file():
        rdy_path = detect_java_readiness_path(service_dir)
        health_paths = (rdy_path, "/health", "/") if rdy_path == "/actuator/health" else ("/", "/health")
        bp_env = {"BP_JVM_VERSION": "17", "BP_OPENTELEMETRY_ENABLED": "true"}
        if workspace_root and (workspace_root / "pom.xml").is_file() and workspace_root != service_dir:
            bp_env["BP_MAVEN_BUILT_MODULE"] = service_name or service_dir.name
        return TechAdapter(
            name="java-maven",
            port=port,
            health_paths=health_paths,
            buildpack_env=bp_env,
        )

    if (service_dir / "build.gradle").is_file() or (service_dir / "build.gradle.kts").is_file():
        rdy_path = detect_java_readiness_path(service_dir)
        health_paths = (rdy_path, "/health", "/") if rdy_path == "/actuator/health" else ("/", "/health")
        return TechAdapter(
            name="java-gradle",
            port=port,
            health_paths=health_paths,
            buildpack_env={"BP_JVM_VERSION": "17", "BP_OPENTELEMETRY_ENABLED": "true"},
        )

    # 2. Node.js: npm / pnpm (require explicit start script or index.js/server.js)
    pkg_json = service_dir / "package.json"
    if pkg_json.is_file():
        pkg_text = pkg_json.read_text(encoding="utf-8", errors="ignore")
        try:
            pkg = json.loads(pkg_text)
        except json.JSONDecodeError:
            pkg = {}
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
        if "start" not in scripts and not (service_dir / "index.js").is_file() and not (service_dir / "server.js").is_file():
            return None
        is_pnpm = (service_dir / "pnpm-lock.yaml").is_file()
        has_otel_dep = "@opentelemetry/" in pkg_text
        start_script = str(scripts.get("start") or "")
        procfile_txt = (service_dir / "Procfile").read_text(encoding="utf-8", errors="ignore") if (service_dir / "Procfile").is_file() else ""
        js_txt = "\n".join(
            p.read_text(encoding="utf-8", errors="ignore")
            for p in list(service_dir.glob("*.js"))[:10] + list(service_dir.glob("*.mjs"))[:10]
        )
        otel_init = (
            ("--require" in start_script and "@opentelemetry/" in start_script)
            or ("--import" in start_script and "@opentelemetry/" in start_script)
            or ("@opentelemetry/" in procfile_txt)
            or ("NodeSDK" in js_txt or "registerInstrumentations" in js_txt)
        )
        otel_ok = has_otel_dep and otel_init
        reason = None if otel_ok else ("node_otel_sdk_not_initialized" if has_otel_dep else "unsupported_node_auto_instrumentation_without_otel_deps")
        return TechAdapter(
            name="node-pnpm" if is_pnpm else "node-npm",
            port=port,
            health_paths=("/health", "/healthz", "/"),
            buildpack_env={},
            otel_supported=otel_ok,
            otel_unsupported_reason=reason,
        )

    # 3. Python: pip / Poetry (require unambiguous entrypoint, including nested run.py)
    pyproject = service_dir / "pyproject.toml"
    req_txt = service_dir / "requirements.txt"
    if pyproject.is_file() or req_txt.is_file():
        py_entry_candidates = ("Procfile", "main.py", "app.py", "app/main.py", "run.py", "server.py", "wsgi.py")
        detected_entry = next((f for f in py_entry_candidates if (service_dir / f).is_file()), None)
        if not detected_entry:
            return None
        py_text = (pyproject.read_text(encoding="utf-8", errors="ignore") if pyproject.is_file() else "") + "\n" + (req_txt.read_text(encoding="utf-8", errors="ignore") if req_txt.is_file() else "")
        is_poetry = "[tool.poetry]" in py_text
        has_otel_dep = "opentelemetry-" in py_text.lower()
        procfile_txt = (service_dir / "Procfile").read_text(encoding="utf-8", errors="ignore") if (service_dir / "Procfile").is_file() else ""
        py_files = [
            p for p in service_dir.rglob("*.py")
            if not any(part in p.parts for part in (".venv", "__pycache__", ".git", "tests"))
        ][:25]
        py_src = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in py_files)
        otel_init = (
            "opentelemetry-instrument" in procfile_txt
            or "set_tracer_provider" in py_src
            or "FastAPIInstrumentor" in py_src
            or "FlaskInstrumentor" in py_src
        )
        otel_ok = has_otel_dep and otel_init
        reason = None if otel_ok else ("python_otel_dependency_not_initialized" if has_otel_dep else "unsupported_python_auto_instrumentation_without_otel_deps")
        bp_env: dict[str, str] = {}
        if detected_entry != "Procfile" and not (service_dir / "Procfile").is_file():
            bp_env["CSCORE_PYTHON_ENTRY"] = detected_entry
        return TechAdapter(
            name="python-poetry" if is_poetry else "python-pip",
            port=port,
            health_paths=("/health", "/healthz", "/"),
            buildpack_env=bp_env,
            otel_supported=otel_ok,
            otel_unsupported_reason=reason,
        )

    # 4. .NET
    csproj_files = list(service_dir.glob("*.csproj"))
    if csproj_files or list(service_dir.glob("*.sln")):
        csproj_text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in csproj_files)
        has_otel_dep = "opentelemetry" in csproj_text.lower()
        cs_src = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in list(service_dir.glob("*.cs"))[:10])
        otel_init = "AddOpenTelemetry" in cs_src or "WithTracing" in cs_src
        otel_ok = has_otel_dep and otel_init
        reason = None if otel_ok else ("dotnet_otel_package_not_initialized" if has_otel_dep else "unsupported_dotnet_auto_instrumentation_without_otel_deps")
        return TechAdapter(
            name="dotnet",
            port=port,
            health_paths=("/health", "/healthz", "/"),
            buildpack_env={},
            otel_supported=otel_ok,
            otel_unsupported_reason=reason,
        )

    # 5. Go Modules (explicitly check if OTel SDK & tracer provider initialization exist)
    go_mod = service_dir / "go.mod"
    if go_mod.is_file():
        has_entry = (service_dir / "main.go").is_file() or (service_dir / "cmd").is_dir()
        if not has_entry:
            return None
        go_mod_text = go_mod.read_text(encoding="utf-8", errors="ignore")
        has_otel_dep = "go.opentelemetry.io/otel" in go_mod_text
        go_src = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in list(service_dir.rglob("*.go"))[:20])
        otel_init = "SetTracerProvider" in go_src or "NewTracerProvider" in go_src
        otel_ok = has_otel_dep and otel_init
        reason = None if otel_ok else ("go_otel_dependency_without_tracer_provider" if has_otel_dep else "unsupported_go_runtime_instrumentation")
        return TechAdapter(
            name="go-modules",
            port=port,
            health_paths=("/health", "/healthz", "/"),
            buildpack_env={},
            otel_supported=otel_ok,
            otel_unsupported_reason=reason,
        )

    return None


def verify_checked_out_sha(repo_dir: Path, expected_sha: str, actual_sha_override: Optional[str] = None) -> tuple[bool, str]:
    """Verify actual checked-out commit SHA matches expected PR head SHA."""
    if actual_sha_override:
        actual = actual_sha_override.strip()
    else:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        actual = (res.stdout or "").strip() if res.returncode == 0 else ""
    return bool(actual and expected_sha and actual.lower() == expected_sha.strip().lower()), actual


def build_paketo_image(
    service_dir: Path,
    image_tag: str,
    adapter: TechAdapter,
    workspace_root: Optional[Path] = None,
    timeout_s: float = 420.0,
) -> tuple[bool, Optional[str]]:
    """Build OCI image without a Dockerfile using Cloud Native Buildpacks (Paketo)."""
    if not shutil.which("pack"):
        return False, "pack CLI is not installed on runner"
    build_path = workspace_root if (adapter.name == "java-maven" and "BP_MAVEN_BUILT_MODULE" in adapter.buildpack_env and workspace_root) else service_dir
    tmp_ctx: Optional[str] = None
    bp_env = {k: v for k, v in adapter.buildpack_env.items() if k != "CSCORE_PYTHON_ENTRY"}
    if "CSCORE_PYTHON_ENTRY" in adapter.buildpack_env:
        tmp_ctx = tempfile.mkdtemp(prefix="cscore_py_bp_")
        copied = Path(tmp_ctx) / "svc"
        shutil.copytree(service_dir, copied, symlinks=False)
        entry = adapter.buildpack_env["CSCORE_PYTHON_ENTRY"]
        cmd_prefix = "opentelemetry-instrument " if adapter.otel_supported else ""
        (copied / "Procfile").write_text(f"web: {cmd_prefix}python {entry}\n", encoding="utf-8")
        build_path = copied

    base_cmd = ["pack", "build", image_tag, "--path", str(build_path), "--builder", PAKETO_BUILDER]
    for k, v in bp_env.items():
        base_cmd.extend(["--env", f"{k}={v}"])
    try:
        res = subprocess.run(
            base_cmd, env=_scrubbed_env(), capture_output=True, text=True, timeout=timeout_s, check=False,
        )
        if res.returncode != 0:
            return False, f"pack build failed (exit {res.returncode}): {(res.stderr or res.stdout)[:240]}"
        combined = f"{res.stdout or ''}\n{res.stderr or ''}"
        if adapter.name in ("java-maven", "java-gradle") and adapter.otel_supported and "opentelemetry" not in combined.lower():
            retry_cmd = [
                *base_cmd,
                "--buildpack", "paketo-buildpacks/java",
                "--buildpack", "paketo-buildpacks/opentelemetry",
            ]
            res2 = subprocess.run(
                retry_cmd, env=_scrubbed_env(), capture_output=True, text=True, timeout=timeout_s, check=False,
            )
            if res2.returncode != 0:
                return False, f"pack OTel build failed (exit {res2.returncode}): {(res2.stderr or res2.stdout)[:240]}"
        return True, None
    except subprocess.TimeoutExpired:
        return False, "pack_build_timeout"
    finally:
        if tmp_ctx:
            shutil.rmtree(tmp_ctx, ignore_errors=True)


def collect_kubernetes_pod_restarts(service_name: str, namespace: Optional[str] = None) -> tuple[Optional[int], str, Optional[str]]:
    """Collect real Kubernetes containerStatuses[].restartCount after observation window."""
    ns = namespace or os.environ.get("CSCORE_K8S_NAMESPACE")
    if not ns or not shutil.which("kubectl"):
        return None, "unavailable_non_kubernetes_runner", None
    try:
        res = subprocess.run(
            ["kubectl", "get", "pods", "-n", ns, "-o", "json"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None, "kubernetes_query_failed", None
        data = json.loads(res.stdout)
        restarts = 0
        matched = False
        for item in data.get("items", []):
            pod_name = (item.get("metadata") or {}).get("name", "")
            labels = (item.get("metadata") or {}).get("labels") or {}
            if service_name in pod_name or labels.get("app") == service_name:
                matched = True
                for cs in (item.get("status") or {}).get("containerStatuses", []):
                    restarts += int(cs.get("restartCount", 0))
        if not matched:
            return None, "kubernetes_pod_not_found", None
        return restarts, "kubernetes_api", datetime.now(timezone.utc).isoformat()
    except Exception:
        return None, "kubernetes_query_error", None


def _parse_k8s_cpu_millicores(raw: str) -> Optional[float]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("n"):
            return int(s[:-1]) / 1_000_000.0
        if s.endswith("u"):
            return int(s[:-1]) / 1_000.0
        if s.endswith("m"):
            return float(s[:-1])
        return float(s) * 1000.0
    except ValueError:
        return None


def _parse_k8s_mem_mi(raw: str) -> Optional[float]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Ki"):
            return float(s[:-2]) / 1024.0
        if s.endswith("Mi"):
            return float(s[:-2])
        if s.endswith("Gi"):
            return float(s[:-2]) * 1024.0
        if s.endswith("Ti"):
            return float(s[:-2]) * 1024.0 * 1024.0
        return float(s) / (1024.0 * 1024.0)
    except ValueError:
        return None


def _normalize_utc_iso(ts: str) -> str:
    dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def collect_k8s_resource_usage(
    namespace: str,
    service_name: str,
    cpu_limit_m: float = 500.0,
    mem_limit_mi: float = 512.0,
    cpu_request_m: Optional[float] = None,
    mem_request_mi: Optional[float] = None,
    min_distinct_timestamps: int = 2,
    observation_timeout_s: float = 40.0,
    poll_interval_s: float = 5.0,
) -> tuple[Optional[float], Optional[float], str, dict[str, Any]]:
    """Poll Metrics Server PodMetrics API and build detailed CPU/Memory resource_usage telemetry."""
    start_mono = time.monotonic()

    def _build_report_dict(
        status: str,
        cpu_samples: list[dict[str, Any]],
        mem_samples: list[dict[str, Any]],
        duration_s: float,
    ) -> dict[str, Any]:
        all_ts = [s["timestamp"] for s in cpu_samples] or [s["timestamp"] for s in mem_samples]
        cpu_block: dict[str, Any] = {
            "average_usage_millicores": round(sum(s["usage_millicores"] for s in cpu_samples) / len(cpu_samples), 2) if cpu_samples else None,
            "peak_usage_millicores": round(max(s["usage_millicores"] for s in cpu_samples), 2) if cpu_samples else None,
            "average_utilization_pct": round(sum(s["utilization_pct"] for s in cpu_samples) / len(cpu_samples), 2) if cpu_samples else None,
            "peak_utilization_pct": round(max(s["utilization_pct"] for s in cpu_samples), 2) if cpu_samples else None,
            "minimum_utilization_pct": round(min(s["utilization_pct"] for s in cpu_samples), 2) if cpu_samples else None,
            "limit_millicores": round(cpu_limit_m, 2),
            "request_millicores": round(cpu_request_m, 2) if cpu_request_m is not None else None,
            "sample_count": len(cpu_samples),
            "samples": cpu_samples,
        }
        mem_block: dict[str, Any] = {
            "average_usage_mib": round(sum(s["usage_mib"] for s in mem_samples) / len(mem_samples), 2) if mem_samples else None,
            "peak_usage_mib": round(max(s["usage_mib"] for s in mem_samples), 2) if mem_samples else None,
            "average_utilization_pct": round(sum(s["utilization_pct"] for s in mem_samples) / len(mem_samples), 2) if mem_samples else None,
            "peak_utilization_pct": round(max(s["utilization_pct"] for s in mem_samples), 2) if mem_samples else None,
            "minimum_utilization_pct": round(min(s["utilization_pct"] for s in mem_samples), 2) if mem_samples else None,
            "limit_mib": round(mem_limit_mi, 2),
            "request_mib": round(mem_request_mi, 2) if mem_request_mi is not None else None,
            "sample_count": len(mem_samples),
            "samples": mem_samples,
        }
        return {
            "schema_version": "1.0",
            "collection_status": status,
            "source": "Kubernetes Metrics API",
            "observation_duration_seconds": round(max(duration_s, 0.0), 2),
            "sample_count": max(len(cpu_samples), len(mem_samples)),
            "first_sample_timestamp": all_ts[0] if all_ts else None,
            "last_sample_timestamp": all_ts[-1] if all_ts else None,
            "cpu": cpu_block,
            "memory": mem_block,
        }

    if not shutil.which("kubectl"):
        return None, None, "kubectl_unavailable", _build_report_dict("unavailable", [], [], 0.0)

    seen_timestamps: set[str] = set()
    cpu_samples: list[dict[str, Any]] = []
    mem_samples: list[dict[str, Any]] = []
    deadline = start_mono + observation_timeout_s

    while time.monotonic() < deadline:
        res = subprocess.run(
            ["kubectl", "get", "--raw", f"/apis/metrics.k8s.io/v1beta1/namespaces/{namespace}/pods"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            try:
                data = json.loads(res.stdout)
                for item in data.get("items", []):
                    pod_name = (item.get("metadata") or {}).get("name", "")
                    raw_ts = item.get("timestamp")
                    if service_name not in pod_name or not raw_ts:
                        continue
                    try:
                        ts = _normalize_utc_iso(str(raw_ts))
                    except ValueError:
                        continue
                    if ts in seen_timestamps:
                        continue
                    total_cpu_m = 0.0
                    total_mem_mi = 0.0
                    got_cpu = False
                    got_mem = False
                    for c in item.get("containers", []):
                        usage = c.get("usage") or {}
                        cm = _parse_k8s_cpu_millicores(usage.get("cpu", ""))
                        mm = _parse_k8s_mem_mi(usage.get("memory", ""))
                        if cm is not None:
                            total_cpu_m += cm
                            got_cpu = True
                        if mm is not None:
                            total_mem_mi += mm
                            got_mem = True
                    if got_cpu or got_mem:
                        seen_timestamps.add(ts)
                        if got_cpu:
                            cpu_samples.append({
                                "timestamp": ts,
                                "usage_millicores": round(total_cpu_m, 2),
                                "utilization_pct": round((total_cpu_m / cpu_limit_m) * 100.0, 2),
                            })
                        if got_mem:
                            mem_samples.append({
                                "timestamp": ts,
                                "usage_mib": round(total_mem_mi, 2),
                                "utilization_pct": round((total_mem_mi / mem_limit_mi) * 100.0, 2),
                            })
            except json.JSONDecodeError:
                pass
        if len(seen_timestamps) >= min_distinct_timestamps:
            break
        time.sleep(poll_interval_s)

    duration_s = time.monotonic() - start_mono
    if len(seen_timestamps) < min_distinct_timestamps:
        status = "partial" if seen_timestamps else "unavailable"
        return None, None, "insufficient_fresh_metrics_timestamps", _build_report_dict(status, cpu_samples, mem_samples, duration_s)

    ru = _build_report_dict("complete", cpu_samples, mem_samples, duration_s)
    return (
        ru["cpu"]["peak_utilization_pct"],
        ru["memory"]["peak_utilization_pct"],
        "k8s_metrics_api_time_series_max",
        ru,
    )


def sample_k8s_pod_metrics(
    namespace: str,
    service_name: str,
    cpu_limit_m: float = 500.0,
    mem_limit_mi: float = 512.0,
    min_distinct_timestamps: int = 2,
    observation_timeout_s: float = 40.0,
    poll_interval_s: float = 5.0,
) -> tuple[Optional[float], Optional[float], str]:
    """Poll Metrics Server PodMetrics API until >= min_distinct_timestamps fresh samples arrive."""
    cpu_pct, mem_pct, method, _ = collect_k8s_resource_usage(
        namespace=namespace,
        service_name=service_name,
        cpu_limit_m=cpu_limit_m,
        mem_limit_mi=mem_limit_mi,
        min_distinct_timestamps=min_distinct_timestamps,
        observation_timeout_s=observation_timeout_s,
        poll_interval_s=poll_interval_s,
    )
    return cpu_pct, mem_pct, method


def sample_process_tree_cpu_mem(
    root_pid: int, samples: int = 3, interval_s: float = 0.5
) -> tuple[Optional[float], Optional[float], str]:
    """Time-series sample CPU% and RSS memory% across root_pid and all descendant processes."""
    if not shutil.which("ps"):
        return None, None, "ps_unavailable"
    cpu_series: list[float] = []
    mem_series: list[float] = []
    for i in range(max(1, samples)):
        res = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,%cpu=,%mem="],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            rows: list[tuple[int, int, float, float]] = []
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    try:
                        rows.append((int(parts[0]), int(parts[1]), float(parts[2]), float(parts[3])))
                    except ValueError:
                        continue
            tree_pids = {root_pid}
            changed = True
            while changed:
                changed = False
                for pid, ppid, _, _ in rows:
                    if ppid in tree_pids and pid not in tree_pids:
                        tree_pids.add(pid)
                        changed = True
            matched = [r for r in rows if r[0] in tree_pids]
            if matched:
                cpu_series.append(round(sum(r[2] for r in matched), 2))
                mem_series.append(round(sum(r[3] for r in matched), 2))
        if i + 1 < samples:
            time.sleep(interval_s)
    if not cpu_series and not mem_series:
        return None, None, "process_not_found"
    return (
        max(cpu_series) if cpu_series else None,
        max(mem_series) if mem_series else None,
        "process_tree_time_series_max",
    )


def _parse_otel_file_export(raw_jsonl: str) -> tuple[list[dict], int]:
    """Parse newline-delimited OTLP JSON export lines into (resourceSpans, json_errors)."""
    resource_spans: list[dict] = []
    json_errors = 0
    for line in (raw_jsonl or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("resourceSpans"), list):
                resource_spans.extend(obj["resourceSpans"])
        except json.JSONDecodeError:
            json_errors += 1
            continue
    return resource_spans, json_errors


def _sanitize_diagnostic_text(raw: str, max_len: int = 1200) -> str:
    """Redact potential tokens/secrets from Kubernetes diagnostic logs."""
    cleaned = re.sub(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._\-+/=]{8,}", r"\1 [REDACTED]", raw or "")
    cleaned = re.sub(r"\b(?:ghp|ghs|gho|ghu|github_pat)_[A-Za-z0-9_]{8,}\b", "[REDACTED_TOKEN]", cleaned)
    return cleaned[-max_len:]


def collect_k8s_runtime_diagnostics(namespace: str, service_name: str) -> dict[str, Any]:
    """Collect Pod conditions, termination reason, exit code, events, and logs without secrets."""
    diag: dict[str, Any] = {
        "pod_conditions": [],
        "last_terminated_reason": None,
        "last_exit_code": None,
        "events": "",
        "previous_logs": "",
        "current_logs": "",
    }
    if not shutil.which("kubectl"):
        return diag
    pods_raw = subprocess.run(
        ["kubectl", "get", "pods", "-n", namespace, "-l", f"app={service_name}", "-o", "json"],
        capture_output=True, text=True, timeout=10, check=False,
    ).stdout or ""
    try:
        items = (json.loads(pods_raw) if pods_raw.strip() else {}).get("items") or []
        if items:
            st = items[0].get("status") or {}
            diag["pod_conditions"] = [
                {"type": c.get("type"), "status": c.get("status"), "reason": c.get("reason")}
                for c in (st.get("conditions") or [])
            ]
            for cs in st.get("containerStatuses") or []:
                term = (cs.get("lastState") or {}).get("terminated")
                if term:
                    diag["last_terminated_reason"] = term.get("reason")
                    diag["last_exit_code"] = term.get("exitCode")
    except json.JSONDecodeError:
        pass
    ev_out = subprocess.run(
        ["kubectl", "get", "events", "-n", namespace, "--sort-by=.lastTimestamp"],
        capture_output=True, text=True, timeout=10, check=False,
    ).stdout or ""
    prev_out = subprocess.run(
        ["kubectl", "logs", "-n", namespace, f"deployment/{service_name}", "--previous", "--tail=30"],
        capture_output=True, text=True, timeout=10, check=False,
    ).stdout or ""
    curr_out = subprocess.run(
        ["kubectl", "logs", "-n", namespace, f"deployment/{service_name}", "--tail=30"],
        capture_output=True, text=True, timeout=10, check=False,
    ).stdout or ""
    diag["events"] = _sanitize_diagnostic_text(ev_out)
    diag["previous_logs"] = _sanitize_diagnostic_text(prev_out)
    diag["current_logs"] = _sanitize_diagnostic_text(curr_out)
    return diag


def _build_controlled_k8s_manifests(
    namespace: str,
    service_name: str,
    image_tag: str,
    port: int,
    readiness_path: str = "/",
    is_java: bool = False,
    otel_service_name: Optional[str] = None,
) -> str:
    """Generate hardened, non-privileged Kubernetes manifests controlled by C-Score."""
    k8s_name = sanitize_k8s_name(service_name)
    otel_svc = otel_service_name or service_name
    cpu_req = "200m" if is_java else "100m"
    cpu_lim = "1000m" if is_java else "500m"
    mem_req = "384Mi" if is_java else "256Mi"
    mem_lim = "1024Mi" if is_java else "512Mi"
    spring_env = ""
    if is_java:
        spring_env = """
            - name: SPRING_CLOUD_CONFIG_ENABLED
              value: "false"
            - name: SPRING_CLOUD_CONFIG_IMPORT_CHECK_ENABLED
              value: "false"
            - name: EUREKA_CLIENT_ENABLED
              value: "false"
            - name: SPRING_BOOT_ADMIN_CLIENT_ENABLED
              value: "false\""""
    return f"""apiVersion: v1
kind: Namespace
metadata:
  name: {namespace}
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: otel-collector-conf
  namespace: {namespace}
data:
  otel-config.yaml: |
    receivers:
      otlp:
        protocols:
          grpc: {{endpoint: 0.0.0.0:4317}}
          http: {{endpoint: 0.0.0.0:4318}}
    exporters:
      file:
        path: /otel-out/traces.json
    service:
      pipelines:
        traces:
          receivers: [otlp]
          exporters: [file]
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: otel-collector
  namespace: {namespace}
spec:
  replicas: 1
  selector:
    matchLabels:
      app: otel-collector
  template:
    metadata:
      labels:
        app: otel-collector
    spec:
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        fsGroup: 10001
      containers:
        - name: otel-collector
          image: {OTEL_COLLECTOR_IMAGE}
          args: ["--config=/conf/otel-config.yaml"]
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          ports:
            - containerPort: 4317
            - containerPort: 4318
          volumeMounts:
            - name: conf
              mountPath: /conf
            - name: otel-out
              mountPath: /otel-out
        - name: trace-reader
          image: busybox:1.36
          command: ["sh", "-c", "sleep 3600"]
          securityContext:
            runAsNonRoot: true
            runAsUser: 10001
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - name: otel-out
              mountPath: /otel-out
              readOnly: true
      volumes:
        - name: conf
          configMap:
            name: otel-collector-conf
        - name: otel-out
          emptyDir: {{}}
---
apiVersion: v1
kind: Service
metadata:
  name: otel-collector
  namespace: {namespace}
spec:
  selector:
    app: otel-collector
  ports:
    - name: otlp-grpc
      port: 4317
      targetPort: 4317
    - name: otlp-http
      port: 4318
      targetPort: 4318
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {k8s_name}
  namespace: {namespace}
  labels:
    app: {k8s_name}
spec:
  replicas: 1
  selector:
    matchLabels:
      app: {k8s_name}
  template:
    metadata:
      labels:
        app: {k8s_name}
    spec:
      containers:
        - name: {k8s_name}
          image: {image_tag}
          imagePullPolicy: IfNotPresent
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          resources:
            requests:
              cpu: "{cpu_req}"
              memory: "{mem_req}"
            limits:
              cpu: "{cpu_lim}"
              memory: "{mem_lim}"
          readinessProbe:
            httpGet:
              path: {readiness_path}
              port: {port}
            initialDelaySeconds: 10
            periodSeconds: 3
            timeoutSeconds: 2
            failureThreshold: 20
          env:
            - name: HOST
              value: "0.0.0.0"
            - name: PORT
              value: "{port}"
            - name: SERVER_PORT
              value: "{port}"
            - name: ASPNETCORE_URLS
              value: "http://0.0.0.0:{port}"
            - name: OTEL_SERVICE_NAME
              value: "{otel_svc}"
            - name: OTEL_JAVAAGENT_ENABLED
              value: "true"
            - name: OTEL_EXPORTER_OTLP_ENDPOINT
              value: "http://otel-collector:4318"
            - name: OTEL_EXPORTER_OTLP_PROTOCOL
              value: "http/protobuf"
            - name: OTEL_TRACES_EXPORTER
              value: "otlp"
            - name: OTEL_METRICS_EXPORTER
              value: "none"
            - name: OTEL_BSP_SCHEDULE_DELAY
              value: "500"{spring_env}
          ports:
            - containerPort: {port}
---
apiVersion: v1
kind: Service
metadata:
  name: {k8s_name}
  namespace: {namespace}
spec:
  selector:
    app: {k8s_name}
  ports:
    - port: {port}
      targetPort: {port}
"""


def _emit_progress(
    job_id: str,
    external_repo: str,
    pr_number: int,
    expected_sha: str,
    workflow_run_id: int,
    stage: str,
    details: Optional[str] = None,
) -> None:
    """Best-effort stage progress callback to backend; never exposes secrets to client code."""
    cb_url = (os.environ.get("CSCORE_CALLBACK_URL") or "").strip().rstrip("/")
    cb_secret = (os.environ.get("CSCORE_RUNNER_CALLBACK_SECRET") or "").strip()
    if not cb_url or not cb_secret:
        return
    body = json.dumps({
        "job_id": job_id,
        "external_repo": external_repo,
        "pr_number": int(pr_number),
        "expected_sha": expected_sha,
        "workflow_run_id": int(workflow_run_id),
        "stage": stage,
        "details": details,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{cb_url}/api/phase3/runner/progress",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-cscore-runner-secret": cb_secret,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:
        pass


def run_runner_phase3(
    *,
    job_id: str,
    external_repo: str,
    pr_number: int,
    expected_sha: str,
    workflow_run_id: int,
    service_name: str,
    repo_dir: Path,
    actual_sha: Optional[str] = None,
    kind_cluster: Optional[str] = None,
    build_timeout_s: float = 420.0,
    startup_timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Execute Dockerfile-less Phase 3 using Paketo Buildpacks + ephemeral KinD Kubernetes."""
    started_at = datetime.now(timezone.utc).isoformat()
    sha_ok, resolved_sha = verify_checked_out_sha(repo_dir, expected_sha, actual_sha_override=actual_sha)
    service_dir = repo_dir / service_name if (repo_dir / service_name).is_dir() else repo_dir
    ns = f"cscore-p3-{re.sub(r'[^a-z0-9-]', '-', job_id.lower())[:40]}"

    evidence: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "external_repo": external_repo,
        "pr_number": pr_number,
        "expected_sha": expected_sha,
        "actual_sha": resolved_sha,
        "sha_verified": sha_ok,
        "workflow_run_id": workflow_run_id,
        "service_name": service_name,
        "technology": None,
        "adapter_version": ADAPTER_VERSION,
        "build_strategy": "paketo_buildpacks",
        "execution_environment": "ephemeral_kind_kubernetes",
        "build_status": "not_run",
        "runtime_status": "not_run",
        "telemetry": {
            "resourceSpans": [],
            "spans": [],
            "http_probes": {
                "tested": 0,
                "http_5xx_count": 0,
                "http_4xx_count": 0,
                "connection_failures": 0,
                "probe_error_rate_pct": None,
                "scope": "probe_derived",
            },
            "cpu_spike_pct": None,
            "mem_spike_pct": None,
            "sampling_method": None,
        },
        "missing_dependencies": [],
        "runtime_diagnostics": None,
        "kubernetes_available": False,
        "pod_restarts": None,
        "pod_restarts_source": "unavailable",
        "pod_restarts_collected_at": None,
        "field_completeness": {},
        "missing_evidence_reasons": [],
        "timestamps": {"started_at": started_at, "completed_at": None},
    }

    def _finalize(ev: dict[str, Any]) -> dict[str, Any]:
        reasons = list(ev["missing_evidence_reasons"])
        tel = ev["telemetry"]
        has_spans = bool(tel["resourceSpans"] or tel["spans"])
        if not has_spans and "otel_spans" not in reasons:
            reasons.append("otel_spans")
        if tel["cpu_spike_pct"] is None and "cpu_spike_pct" not in reasons:
            reasons.append("cpu_spike_pct")
        if tel["mem_spike_pct"] is None and "mem_spike_pct" not in reasons:
            reasons.append("mem_spike_pct")
        if tel["http_probes"]["probe_error_rate_pct"] is None and "error_rate_pct" not in reasons:
            reasons.append("error_rate_pct")
        if ev["pod_restarts"] is None and "pod_restarts" not in reasons:
            reasons.append("pod_restarts")
        ev["missing_evidence_reasons"] = reasons
        ev["field_completeness"] = {
            "otel_spans": has_spans,
            "cpu_spike_pct": tel["cpu_spike_pct"] is not None,
            "mem_spike_pct": tel["mem_spike_pct"] is not None,
            "error_rate_pct": tel["http_probes"]["probe_error_rate_pct"] is not None,
            "pod_restarts": ev["pod_restarts"] is not None,
        }
        ev["timestamps"]["completed_at"] = datetime.now(timezone.utc).isoformat()
        return ev

    if not sha_ok:
        evidence["build_status"] = "sha_mismatch"
        evidence["runtime_status"] = "aborted"
        evidence["missing_evidence_reasons"].append(f"sha_mismatch: expected={expected_sha} actual={resolved_sha}")
        return _finalize(evidence)

    adapter = detect_technology(service_dir, service_name=service_name, workspace_root=repo_dir)
    if adapter is None:
        evidence["build_status"] = "unsupported_technology"
        evidence["runtime_status"] = "not_run"
        evidence["missing_evidence_reasons"].append("unsupported_technology")
        return _finalize(evidence)

    evidence["technology"] = adapter.name
    if not adapter.otel_supported and adapter.otel_unsupported_reason:
        evidence["missing_evidence_reasons"].append(adapter.otel_unsupported_reason)

    _emit_progress(job_id, external_repo, pr_number, expected_sha, workflow_run_id, "Building Microservices", f"Detected {adapter.name} for {service_name}")
    image_tag = f"cscore-p3-{re.sub(r'[^a-z0-9-]', '-', service_name.lower())}:{job_id[:16]}"
    built_ok, build_err = build_paketo_image(service_dir, image_tag, adapter, workspace_root=repo_dir, timeout_s=build_timeout_s)
    if not built_ok:
        evidence["build_status"] = "build_failed"
        evidence["missing_evidence_reasons"].append(build_err or "build_failed")
        return _finalize(evidence)
    evidence["build_status"] = "succeeded"

    if not shutil.which("kubectl"):
        evidence["runtime_status"] = "kubernetes_unavailable"
        evidence["missing_evidence_reasons"].append("kubectl_unavailable")
        return _finalize(evidence)

    cluster_name = kind_cluster or f"cscore-kind-{job_id}"
    if shutil.which("kind"):
        subprocess.run(["kind", "load", "docker-image", image_tag, "--name", cluster_name], capture_output=True, text=True, timeout=120, check=False)

    is_java = adapter.name in ("java-maven", "java-gradle")
    readiness_path = adapter.health_paths[0] if adapter.health_paths else "/"
    cpu_req_m = 200.0 if is_java else 100.0
    cpu_lim_m = 1000.0 if is_java else 500.0
    mem_req_mi = 384.0 if is_java else 256.0
    mem_lim_mi = 1024.0 if is_java else 512.0

    k8s_svc = sanitize_k8s_name(service_name)
    manifest_path = Path(tempfile.gettempdir()) / f"{ns}.yaml"
    _emit_progress(job_id, external_repo, pr_number, expected_sha, workflow_run_id, "Deploying Microservices", f"Starting {service_name} in isolated KinD cluster")
    try:
        manifest_path.write_text(
            _build_controlled_k8s_manifests(
                ns, k8s_svc, image_tag, adapter.port,
                readiness_path=readiness_path, is_java=is_java, otel_service_name=service_name,
            ),
            encoding="utf-8",
        )
        apply_res = subprocess.run(["kubectl", "apply", "-f", str(manifest_path)], capture_output=True, text=True, timeout=30, check=False)
        if apply_res.returncode != 0:
            evidence["runtime_status"] = "execution_failed"
            evidence["missing_evidence_reasons"].append(
                f"kubectl_apply_failed: {_sanitize_diagnostic_text(apply_res.stderr or apply_res.stdout or '', max_len=240)}"
            )
            return _finalize(evidence)

        wait_otel = subprocess.run(["kubectl", "wait", "-n", ns, "--for=condition=available", "deployment/otel-collector", "--timeout=60s"], capture_output=True, text=True, timeout=70, check=False)
        if wait_otel.returncode != 0:
            evidence["missing_evidence_reasons"].append(
                f"otel_collector_not_ready: {(wait_otel.stderr or wait_otel.stdout)[:200]}"
            )
        wait_app = subprocess.run(["kubectl", "wait", "-n", ns, "--for=condition=available", f"deployment/{k8s_svc}", f"--timeout={int(startup_timeout_s)}s"], capture_output=True, text=True, timeout=int(startup_timeout_s) + 15, check=False)

        if wait_app.returncode != 0:
            evidence["runtime_status"] = "startup_timeout"
            diag = collect_k8s_runtime_diagnostics(ns, k8s_svc)
            evidence["runtime_diagnostics"] = diag
            combined = f"{diag.get('previous_logs', '')}\n{diag.get('current_logs', '')}"
            for marker in ("Connection refused", "ECONNREFUSED", "UnknownHostException", "CrashLoopBackOff"):
                if marker.lower() in combined.lower():
                    evidence["missing_dependencies"].append(marker)
            evidence["missing_evidence_reasons"].append("kubernetes_deployment_not_ready")
            pod_r, pod_src, pod_ts = collect_kubernetes_pod_restarts(k8s_svc, namespace=ns)
            evidence["kubernetes_available"] = pod_r is not None
            evidence["pod_restarts"] = pod_r
            evidence["pod_restarts_source"] = pod_src
            evidence["pod_restarts_collected_at"] = pod_ts
            return _finalize(evidence)

        evidence["runtime_status"] = "running"
        _emit_progress(job_id, external_repo, pr_number, expected_sha, workflow_run_id, "Collecting Runtime Telemetry", f"Probing {service_name} and collecting metrics/traces")
        probe_urls = " ".join(f"http://{k8s_svc}:{adapter.port}{p}" for p in adapter.health_paths)
        probe_res = subprocess.run(
            [
                "kubectl", "run", "cscore-probe", "-n", ns, "--rm", "-i", "--restart=Never",
                "--image=curlimages/curl:8.7.1", "--", "sh", "-c",
                f"for u in {probe_urls}; do code=$(curl -s -o /dev/null -w '%{{http_code}}' --max-time 3 \"$u\" || true); echo \"${{code:-000}}\"; done",
            ],
            capture_output=True, text=True, timeout=45, check=False,
        )
        tested = err_5xx = err_4xx = conn_failed = 0
        for line in (probe_res.stdout or "").splitlines():
            s = line.strip()
            if s.isdigit():
                code = int(s)
                if code == 0:
                    conn_failed += 1
                elif code >= 500:
                    tested += 1
                    err_5xx += 1
                elif 400 <= code < 500:
                    tested += 1
                    err_4xx += 1
                else:
                    tested += 1

        cpu_pct, mem_pct, samp_method, resource_usage = collect_k8s_resource_usage(
            ns,
            k8s_svc,
            cpu_limit_m=cpu_lim_m,
            mem_limit_mi=mem_lim_mi,
            cpu_request_m=cpu_req_m,
            mem_request_mi=mem_req_mi,
            min_distinct_timestamps=2,
            observation_timeout_s=20.0,
            poll_interval_s=3.0,
        )
        evidence["telemetry"]["cpu_spike_pct"] = cpu_pct
        evidence["telemetry"]["mem_spike_pct"] = mem_pct
        evidence["telemetry"]["sampling_method"] = samp_method
        evidence["resource_usage"] = resource_usage
        evidence["telemetry"]["http_probes"] = {
            "tested": tested,
            "http_5xx_count": err_5xx,
            "http_4xx_count": err_4xx,
            "connection_failures": conn_failed,
            "probe_error_rate_pct": round((err_5xx / tested) * 100.0, 2) if tested > 0 else None,
            "scope": "probe_derived",
        }

        pod_r, pod_src, pod_ts = collect_kubernetes_pod_restarts(k8s_svc, namespace=ns)
        evidence["kubernetes_available"] = pod_r is not None
        evidence["pod_restarts"] = pod_r
        evidence["pod_restarts_source"] = pod_src
        evidence["pod_restarts_collected_at"] = pod_ts
        if (pod_r and pod_r > 0) or tested == 0:
            evidence["runtime_diagnostics"] = collect_k8s_runtime_diagnostics(ns, k8s_svc)

        time.sleep(2.0)
        trace_exec = subprocess.run(
            ["kubectl", "exec", "-n", ns, "deployment/otel-collector", "-c", "trace-reader", "--", "sh", "-c", "test -r /otel-out/traces.json && cat /otel-out/traces.json"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        raw_traces = trace_exec.stdout or ""
        parsed_spans, json_errs = _parse_otel_file_export(raw_traces) if trace_exec.returncode == 0 else ([], 0)
        evidence["telemetry"]["resourceSpans"] = parsed_spans
        if trace_exec.returncode != 0 or not parsed_spans or json_errs > 0:
            diag = evidence["runtime_diagnostics"] or {}
            diag["otel_retrieval"] = {
                "exec_returncode": trace_exec.returncode,
                "exec_stderr": _sanitize_diagnostic_text(trace_exec.stderr or "", max_len=300),
                "raw_bytes": len(raw_traces),
                "json_errors": json_errs,
            }
            if is_java:
                jvm_env = subprocess.run(
                    ["kubectl", "exec", "-n", ns, f"deployment/{k8s_svc}", "--", "printenv", "JAVA_TOOL_OPTIONS"],
                    capture_output=True, text=True, timeout=10, check=False,
                )
                diag["java_tool_options"] = _sanitize_diagnostic_text(jvm_env.stdout or jvm_env.stderr or "", max_len=300)
            evidence["runtime_diagnostics"] = diag
        return _finalize(evidence)
    except Exception as exc:
        evidence["runtime_status"] = "execution_failed"
        evidence["missing_evidence_reasons"].append(f"runner_runtime_exception: {type(exc).__name__}: {str(exc)[:180]}")
        return _finalize(evidence)
    finally:
        try:
            subprocess.run(["kubectl", "delete", "namespace", ns, "--ignore-not-found=true", "--wait=false"], capture_output=True, check=False)
        except Exception:
            pass
        if manifest_path.exists():
            manifest_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="C-Score Dockerfile-Less KinD Phase 3 Collector")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--external-repo", required=True)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--workflow-run-id", required=True, type=int)
    parser.add_argument("--service", required=True)
    parser.add_argument("--repo-dir", required=True)
    parser.add_argument("--kind-cluster", default="")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    result = run_runner_phase3(
        job_id=args.job_id,
        external_repo=args.external_repo,
        pr_number=args.pr_number,
        expected_sha=args.expected_sha,
        workflow_run_id=args.workflow_run_id,
        service_name=args.service,
        repo_dir=Path(args.repo_dir),
        kind_cluster=args.kind_cluster or None,
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(f"{out_path.suffix}.tmp")
    tmp_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    os.replace(tmp_path, out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
