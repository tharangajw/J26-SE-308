import time
import urllib.request
import urllib.parse
import json
from typing import Dict, List, Any, Optional
import numpy as np
import pandas as pd
from feature_normalizer import (
    DiagnosticSignals,
    FeatureNormalizer,
    get_default_normalizer,
    normalize_cpu,
    normalize_error_rate,
    normalize_latency,
    normalize_memory,
)


# Time-series data pipeline engine using Pandas and NumPy to align streaming metrics
# onto a uniform 5-second grid, impute scrape dropouts, and output canonical normalized vectors
# via the shared FeatureNormalizer (single source of truth).
class LiveTelemetryPipelineEngine:
    # Sets up rolling metric buffers per microservice and binds the shared FeatureNormalizer
    # so pipeline outputs match both offline training and live Isolation Forest inference.
    def __init__(
        self,
        collector_url: str = "http://telemetry-collector:8787",
        normalizer: Optional[FeatureNormalizer] = None,
    ):
        self.collector_url = collector_url
        self.normalizer = normalizer or get_default_normalizer()
        # Rolling history of real snapshots per service: service_id -> list of raw dicts
        self.history_buffer: Dict[str, List[Dict[str, Any]]] = {}
        self.latest_limits: Dict[str, Dict[str, Optional[float]]] = {}
        self.latest_diagnostics: Dict[str, DiagnosticSignals] = {}
        self.max_buffer_len = 60  # 5 minutes of 5s samples
        self.rps_reference_max = 1000.0

    # Performs HTTP GET requests preferring the configured COLLECTOR_URL first,
    # with localhost fallbacks for local non-Docker development.
    def _fetch_json(self, path: str, timeout: float = 1.5) -> Optional[Dict[str, Any]]:
        base_urls = list(dict.fromkeys([
            self.collector_url.rstrip("/"),
            "http://localhost:8787",
            "http://127.0.0.1:8787",
        ]))
        for base in base_urls:
            url = f"{base}{path}"
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        return json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
        return None

    # Normalizes raw numeric metrics using the shared per-service FeatureNormalizer
    # (CPU/limit, RAM/limit, P95/SLO, FailedRequests/TotalRequests).
    def normalize_value(
        self,
        value: float,
        feature: str,
        service_id: str = "",
    ) -> float:
        limits = self.latest_limits.get(service_id) or {}
        profile = self.normalizer.resolve_profile(
            service_id=service_id,
            live_cpu_limit_millicores=limits.get("cpuLimitMillicores"),
            live_memory_limit_mb=limits.get("memoryLimitMB"),
            live_latency_slo_ms=limits.get("latencySloMs"),
        )
        if feature == "cpu_millicores":
            return normalize_cpu(value, profile.cpu_limit_millicores)
        if feature == "memory_mb":
            return normalize_memory(value, profile.memory_limit_mb)
        if feature in ("p95_latency_ms", "p99_latency_ms"):
            return normalize_latency(value, profile.latency_slo_ms)
        if feature == "rps":
            return round(float(np.clip(max(0.0, float(value)) / self.rps_reference_max, 0.0, 1.0)), 4)
        return round(float(np.clip(float(value), 0.0, 1.0)), 4)

    # Ingests a raw telemetry snapshot, extracts Prometheus/Loki/K8s signals + per-service limits
    # + request-based error counters (keeping OOM/packet drops as separate diagnostics),
    # and appends the record into a 5-minute sliding window history buffer.
    def ingest_live_snapshot(self, snap: Dict[str, Any]) -> Dict[str, Any]:
        service_id = snap.get("serviceId", "unknown")
        ts_ms = int(snap.get("timestamp") or int(time.time() * 1000))
        prom = snap.get("prometheus") or {}
        loki = snap.get("loki") or {}
        k8s = snap.get("k8s") or {}
        raw_diag = prom.get("diagnostics") or snap.get("diagnostics") or {}

        cpu = prom.get("cpuUsageMillicores")
        mem = prom.get("memoryUsageMB")
        p95 = prom.get("p95LatencyMs")
        p99 = prom.get("p99LatencyMs")
        avg_lat = prom.get("avgResponseTimeMs")
        rps = prom.get("rps")
        failed_requests = float(prom.get("failedRequests") or 0.0)
        total_requests = float(prom.get("totalRequests") or 0.0)
        errors = int(loki.get("errorCount") or 0)
        replicas = int(k8s.get("podReplicaCount") or (1 if (cpu or mem or avg_lat) else 0))

        self.latest_limits[service_id] = {
            "cpuLimitMillicores": k8s.get("cpuLimitMillicores") or prom.get("cpuLimitMillicores"),
            "memoryLimitMB": k8s.get("memoryLimitMB") or prom.get("memoryLimitMB"),
            "latencySloMs": k8s.get("latencySloMs") or prom.get("latencySloMs"),
        }
        self.latest_diagnostics[service_id] = DiagnosticSignals(
            oom_events=float(raw_diag.get("oomEvents") or 0.0),
            network_packet_drops=float(raw_diag.get("networkPacketDrops") or 0.0),
            network_receive_errors=float(raw_diag.get("networkReceiveErrors") or 0.0),
            memory_failures=float(raw_diag.get("memoryFailures") or 0.0),
            loki_error_logs=errors,
            loki_total_logs=int(loki.get("totalCount") or 0),
        )

        record = {
            "service_id": service_id,
            "timestamp_ms": ts_ms,
            "cpu_millicores": float(cpu) if cpu is not None else np.nan,
            "memory_mb": float(mem) if mem is not None else np.nan,
            "p95_latency_ms": float(p95) if p95 is not None else np.nan,
            "p99_latency_ms": float(p99) if p99 is not None else np.nan,
            "avg_latency_ms": float(avg_lat) if avg_lat is not None else np.nan,
            "rps": float(rps) if rps is not None else np.nan,
            "failed_requests": failed_requests,
            "total_requests": total_requests,
            "error_count": errors,
            "replica_count": replicas,
        }

        buf = self.history_buffer.setdefault(service_id, [])
        buf.append(record)
        window_start_ms = ts_ms - 300_000
        buf[:] = [sample for sample in buf if sample["timestamp_ms"] >= window_start_ms]
        if len(buf) > self.max_buffer_len:
            del buf[0 : len(buf) - self.max_buffer_len]

        return record

    # Executes the complete preprocessing pipeline for a microservice: fetches live telemetry,
    # aligns observations to 5s buckets, imputes missing values, and calculates normalized features.
    def process_service_pipeline(
        self,
        service_id: str,
        imputation_method: str = "linear_interpolation",
    ) -> Dict[str, Any]:
        """
        Fetches live snapshot from Telemetry Collector (:8787), appends to time-series buffer,
        runs Pandas 5-second grid alignment, missing value imputation, and Min-Max [0, 1] scaling.
        """
        encoded = urllib.parse.quote(service_id)
        snap_resp = self._fetch_json(f"/api/telemetry/snapshot?services={encoded}")
        snapshots = (snap_resp or {}).get("snapshots") or []

        target_snap = None
        for s in snapshots:
            if s.get("serviceId") == service_id:
                target_snap = s
                break
        if not target_snap and snapshots:
            target_snap = snapshots[0]

        if target_snap:
            self.ingest_live_snapshot(target_snap)

        buf = self.history_buffer.get(service_id, [])
        if not buf:
            return {
                "serviceId": service_id,
                "hasTelemetry": False,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "pipelineEngine": "Python Pandas + NumPy Preprocessing Pipeline",
                "pipelineStatus": "NO_TELEMETRY_DATA",
                "rawInputs": {
                    "cpuUsageMillicores": 0.0,
                    "memoryUsageMB": 0.0,
                    "p95LatencyMs": 0.0,
                    "p99LatencyMs": 0.0,
                    "rps": 0.0,
                    "errorCount": 0,
                    "replicaCount": 0,
                },
                "imputedMetrics": {
                    "missingValuesDetected": 0,
                    "imputedFields": [],
                    "imputationMethod": imputation_method,
                    "samplesInWindow": 0,
                },
                "normalizedFeatures": {
                    "normalizedCpu": 0.0,
                    "normalizedMemory": 0.0,
                    "normalizedLatency": 0.0,
                    "normalizedRps": 0.0,
                    "normalizedErrorRate": 0.0,
                    "normalizedAvailability": 0.0,
                },
                "processedVectors": [0.0, 0.0, 0.0, 0.0, 0.0],
                "timeSeriesGrid": [],
            }

        # Step 1: Bucket timestamps onto a strict 5-second UTC grid and aggregate
        # simultaneous multi-pod metrics using mean averaging.
        df = pd.DataFrame(buf)
        df["grid_ts_ms"] = (df["timestamp_ms"] // 5000) * 5000

        numeric_cols = [
            "cpu_millicores",
            "memory_mb",
            "p95_latency_ms",
            "p99_latency_ms",
            "avg_latency_ms",
            "rps",
            "failed_requests",
            "total_requests",
            "error_count",
            "replica_count",
        ]

        grid_df = df.groupby("grid_ts_ms", as_index=False)[numeric_cols].mean()
        grid_df = grid_df.sort_values("grid_ts_ms").reset_index(drop=True)

        # Reindex to continuous 5-second UTC grid if multiple points exist
        if len(grid_df) >= 2:
            min_ts = int(grid_df["grid_ts_ms"].min())
            max_ts = int(grid_df["grid_ts_ms"].max())
            # Keep the full five-minute anomaly-analysis window.
            min_ts = max(min_ts, max_ts - 300_000)
            full_grid = pd.DataFrame({"grid_ts_ms": list(range(min_ts, max_ts + 5000, 5000))})
            grid_df = pd.merge(full_grid, grid_df, on="grid_ts_ms", how="left")

        # Count missing cells before imputation
        feature_cols = ["cpu_millicores", "memory_mb", "p95_latency_ms", "p99_latency_ms", "rps"]
        missing_mask = grid_df[feature_cols].isna()
        missing_count = int(missing_mask.sum().sum())
        imputed_field_names = [
            col for col in feature_cols if bool(missing_mask[col].any())
        ]

        # Step 2: Handle scrape gaps by interpolating missing data points across time
        # using the selected strategy (linear interpolation, forward-fill, or zero-fill).
        imputed_df = grid_df.copy()
        if imputation_method == "zero_fill":
            imputed_df[numeric_cols] = imputed_df[numeric_cols].fillna(0.0)
        elif imputation_method == "forward_fill":
            imputed_df[numeric_cols] = imputed_df[numeric_cols].ffill().bfill().fillna(0.0)
        else:
            imputed_df[numeric_cols] = (
                imputed_df[numeric_cols]
                .interpolate(method="linear", limit_direction="both")
                .ffill()
                .bfill()
                .fillna(0.0)
            )

        latest = imputed_df.iloc[-1]
        raw_cpu = round(float(latest["cpu_millicores"]), 2)
        raw_mem = round(float(latest["memory_mb"]), 2)
        raw_p95 = round(float(latest["p95_latency_ms"]), 2)
        raw_p99 = round(float(latest["p99_latency_ms"]), 2)
        raw_rps = round(float(latest["rps"]), 2)
        raw_failed_req = max(0.0, float(latest.get("failed_requests", 0.0)))
        raw_total_req = max(0.0, float(latest.get("total_requests", 0.0)))
        raw_err = int(round(float(latest["error_count"])))
        raw_rep = int(round(float(latest["replica_count"])))

        has_telemetry = bool(
            raw_cpu > 0
            or raw_mem > 0
            or raw_p95 > 0
            or raw_rps > 0
            or raw_rep > 0
            or len(buf) > 0
        )

        # Step 3: Normalize raw metrics via the shared FeatureNormalizer (per-service limits + latency SLO + request error rate)
        limits = self.latest_limits.get(service_id) or {}
        diag = self.latest_diagnostics.get(service_id) or DiagnosticSignals(loki_error_logs=raw_err)
        norm_result = self.normalizer.normalize_metrics(
            service_id=service_id,
            cpu_usage_millicores=raw_cpu,
            memory_usage_mb=raw_mem,
            p95_latency_ms=raw_p95,
            failed_requests=raw_failed_req,
            total_requests=raw_total_req,
            live_cpu_limit_millicores=limits.get("cpuLimitMillicores"),
            live_memory_limit_mb=limits.get("memoryLimitMB"),
            live_latency_slo_ms=limits.get("latencySloMs"),
            diagnostics=diag,
            decimals=4,
        )
        norm_cpu = norm_result.cpu_norm
        norm_mem = norm_result.memory_norm
        norm_lat = norm_result.latency_norm
        norm_rps = self.normalize_value(raw_rps, "rps", service_id)
        norm_err = norm_result.error_rate
        norm_avail = 1.0 if raw_rep > 0 else (1.0 if has_telemetry else 0.0)

        # Build time-series array for charts
        ts_records = []
        for idx, row in imputed_df.tail(15).iterrows():
            ts_val = int(row["grid_ts_ms"])
            was_missing = bool(missing_mask.loc[idx].any()) if idx in missing_mask.index else False
            c_val = round(float(row["cpu_millicores"]), 2)
            m_val = round(float(row["memory_mb"]), 2)
            l_val = round(float(row["p95_latency_ms"]), 2)
            r_val = round(float(row["rps"]), 2)
            ts_records.append(
                {
                    "timeSlot": time.strftime("%H:%M:%S", time.gmtime(ts_val / 1000.0)),
                    "timestampMs": ts_val,
                    "serviceId": service_id,
                    "isImputed": was_missing,
                    "raw": {
                        "cpuMillicores": c_val,
                        "memoryMB": m_val,
                        "latencyMs": l_val,
                        "requestRateRps": r_val,
                    },
                    "normalized": {
                        "cpuMillicores": normalize_cpu(c_val, norm_result.profile.cpu_limit_millicores),
                        "memoryMB": normalize_memory(m_val, norm_result.profile.memory_limit_mb),
                        "latencyMs": normalize_latency(l_val, norm_result.profile.latency_slo_ms),
                        "requestRateRps": self.normalize_value(r_val, "rps", service_id),
                    },
                }
            )

        return {
            "serviceId": service_id,
            "hasTelemetry": has_telemetry,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "pipelineEngine": "Python 3.11 (Pandas 5s Resample + Shared Per-Service Limit & SLO Normalizer)",
            "pipelineStatus": "COMPLETED_SUCCESSFULLY" if has_telemetry else "NO_ACTIVE_METRICS",
            "normalizationProfile": norm_result.profile.to_dict(),
            "diagnostics": norm_result.diagnostics.to_dict(),
            "rawInputs": {
                "cpuUsageMillicores": raw_cpu,
                "memoryUsageMB": raw_mem,
                "p95LatencyMs": raw_p95,
                "p99LatencyMs": raw_p99,
                "rps": raw_rps,
                "failedRequests": round(raw_failed_req, 4),
                "totalRequests": round(raw_total_req, 4),
                "errorCount": raw_err,
                "replicaCount": raw_rep,
            },
            "imputedMetrics": {
                "missingValuesDetected": missing_count,
                "imputedFields": imputed_field_names,
                "imputationMethod": f"Pandas {imputation_method} (5s UTC grid)",
                "samplesInWindow": len(imputed_df),
            },
            "normalizedFeatures": {
                "normalizedCpu": norm_cpu,
                "normalizedMemory": norm_mem,
                "normalizedLatency": norm_lat,
                "normalizedRps": norm_rps,
                "normalizedErrorRate": norm_err,
                "normalizedAvailability": norm_avail,
            },
            "processedVectors": [norm_cpu, norm_mem, norm_lat, norm_err, norm_avail],
            "timeSeriesGrid": ts_records,
        }
