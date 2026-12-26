import os
import logging
import time
import urllib.request
import urllib.parse
import json
import concurrent.futures
from typing import Dict, List, Any, Optional
import numpy as np
from isolation_forest import AnomalyDetectionService


SAATY_SCALE_VALUES = np.array(
    [
        1.0 / 9.0,
        1.0 / 8.0,
        1.0 / 7.0,
        1.0 / 6.0,
        1.0 / 5.0,
        1.0 / 4.0,
        1.0 / 3.0,
        1.0 / 2.0,
        1.0,
        2.0,
        3.0,
        4.0,
        5.0,
        6.0,
        7.0,
        8.0,
        9.0,
    ],
    dtype=float,
)
PSCORE_HISTORY_INTERVAL_SECONDS = 60
MATURITY_TIER_WINDOW_MS = 60 * 60 * 1000
MATURITY_TIER_MAX_POINTS = 60
ANOMALY_WINDOW_MS = 5 * 60 * 1000
logger = logging.getLogger(__name__)


# Quantizes an arbitrary continuous importance ratio to the closest discrete
# value on Saaty's 1-9 fundamental Analytic Hierarchy Process (AHP) scale
# using log-space distance so snapping is strictly reciprocal: snap(a/b) = 1/snap(b/a).
def _snap_to_saaty_scale(ratio: float) -> float:
    safe_ratio = float(np.clip(ratio, 1.0 / 9.0, 9.0))
    idx = int(np.argmin(np.abs(np.log(SAATY_SCALE_VALUES) - np.log(safe_ratio))))
    return float(SAATY_SCALE_VALUES[idx])


# Performance (15%) + Scalability (20%) = 35% Operational Performance (OP) Assessment Rubric
PERF_RUBRIC_WEIGHTS = {
    "drift": 4.0,       # 4% of overall maturity -> 4/15 (26.7%) of P-Score
    "fanout": 3.0,      # 3% of overall maturity -> 3/15 (20.0%) of P-Score
    "throughput": 3.0,  # 3% of overall maturity -> 3/15 (20.0%) of P-Score
    "resource": 2.0,    # 2% of overall maturity -> 2/15 (13.3%) of P-Score
    "anomaly": 3.0,     # 3% of overall maturity -> 3/15 (20.0%) of P-Score
}
SCALABILITY_RUBRIC_WEIGHTS = {
    "scalingResponsiveness": 7.0,
    "resourceElasticity": 6.0,
    "scalingStability": 7.0,
}


# Core evaluation engine that calculates 5-component composite P-Scores, validates 5x5 AHP consistency,
# evaluates throughput & resource efficiency, Apdex & tail-latency ratios, and remediation projections.
class PScoreAndRecommendationEngine:
    # Initializes 5-component scoring weights derived from the 15% Performance rubric
    # (Drift 4%, Fan-Out 3%, Throughput Efficiency 3%, Resource Efficiency 2%, ML Anomaly 3%),
    # links the ML anomaly detector, and loads historical P-Score evaluations.
    def __init__(
        self,
        detector: AnomalyDetectionService,
        collector_url: str = "http://telemetry-collector:8787",
        history_path: Optional[str] = None,
        sync_to_collector: Optional[bool] = None,
    ):
        self.detector = detector
        self.collector_url = collector_url
        total_rubric = sum(PERF_RUBRIC_WEIGHTS.values())
        self.default_weights = {
            k: round(v / total_rubric, 4) for k, v in PERF_RUBRIC_WEIGHTS.items()
        }
        self.sync_to_collector = (
            bool(sync_to_collector)
            if sync_to_collector is not None
            else (history_path is None)
        )
        self._mongo_history_synced = False
        self.history_path = history_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "data",
            "pscore_history.json",
        )
        self.pscore_history: List[Dict[str, Any]] = []
        self.max_history_points = MATURITY_TIER_MAX_POINTS
        self._last_recorded_ts = 0.0
        self.anomaly_sample_windows: Dict[str, List[Dict[str, Any]]] = {}
        self.throughput_baselines: Dict[str, float] = {}
        self._load_pscore_history()

    # Loads the recent sliding history of cluster P-Score snapshots from MongoDB (with JSON fallback).
    def _load_pscore_history(self) -> None:
        try:
            if os.path.exists(self.history_path):
                with open(self.history_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    self.pscore_history = loaded[-self.max_history_points :]
                    if self.pscore_history:
                        self._last_recorded_ts = (
                            float(self.pscore_history[-1].get("timestampMs", 0)) / 1000.0
                        )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            logger.exception("Unable to load P-Score history")
            self.pscore_history = []

        if self.sync_to_collector:
            self._sync_history_from_mongo()

    def _sync_history_from_mongo(self) -> bool:
        resp = self._fetch_json(
            f"/api/telemetry/pscore-history?limit={self.max_history_points}",
            timeout=1.5,
        )
        if not isinstance(resp, dict) or not isinstance(resp.get("history"), list):
            return False

        self._mongo_history_synced = True
        mongo_points = resp["history"][-self.max_history_points :]
        if mongo_points:
            self.pscore_history = mongo_points
            self._last_recorded_ts = (
                float(self.pscore_history[-1].get("timestampMs", 0)) / 1000.0
            )
            self._persist_pscore_history()
        return True

    # Writes the in-memory P-Score trend history to disk for persistent dashboard charting.
    def _persist_pscore_history(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
            with open(self.history_path, "w", encoding="utf-8") as f:
                json.dump(self.pscore_history, f, indent=2)
        except OSError:
            logger.exception("Unable to persist P-Score history")

    # Records one time-stamped cluster score snapshot per minute
    # and persists it to both MongoDB (via telemetry-collector) and local JSON cache.
    def _record_pscore_snapshot(
        self,
        overall_pscore: float,
        drift_health: float,
        fanout_health: float,
        anomaly_health: float,
        cluster_apdex: float,
        throughput_health: float = 100.0,
        resource_health: float = 100.0,
    ) -> List[Dict[str, Any]]:
        if overall_pscore <= 0:
            return self.pscore_history

        now = time.time()
        if (
            not self.pscore_history
            or now - self._last_recorded_ts >= PSCORE_HISTORY_INTERVAL_SECONDS
        ):
            entry = {
                "timestampMs": int(now * 1000),
                "timeSlot": time.strftime("%H:%M:%S", time.localtime(now)),
                "overallPScore": round(overall_pscore, 1),
                "driftHealthScore": round(drift_health, 1),
                "fanOutHealthScore": round(fanout_health, 1),
                "throughputHealthScore": round(throughput_health, 1),
                "resourceHealthScore": round(resource_health, 1),
                "anomalyHealthScore": round(anomaly_health, 1),
                "apdexScore": round(cluster_apdex * 100.0, 1),
            }
            self.pscore_history.append(entry)
            if len(self.pscore_history) > self.max_history_points:
                del self.pscore_history[
                    0 : len(self.pscore_history) - self.max_history_points
                ]
            self._last_recorded_ts = now
            self._persist_pscore_history()
            if self.sync_to_collector:
                self._post_json("/api/telemetry/pscore-history", entry, timeout=1.0)

        return self.pscore_history

    def _fetch_json(self, path: str, timeout: float = 1.5) -> Optional[Dict[str, Any]]:
        base_urls = list(dict.fromkeys([
            self.collector_url.rstrip("/"),
            "http://127.0.0.1:8787",
            "http://localhost:8787",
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

    def _post_json(
        self, path: str, payload: Dict[str, Any], timeout: float = 1.0
    ) -> Optional[Dict[str, Any]]:
        base_urls = list(dict.fromkeys([
            self.collector_url.rstrip("/"),
            "http://127.0.0.1:8787",
            "http://localhost:8787",
        ]))
        body = json.dumps(payload).encode("utf-8")
        for base in base_urls:
            url = f"{base}{path}"
            try:
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        return json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
        return None

    def _rolling_anomaly_vector(
        self, service_id: str, feature_vector: List[float], uptime_seconds: float
    ) -> List[float]:
        now_ms = int(time.time() * 1000)
        window = self.anomaly_sample_windows.setdefault(service_id, [])
        if (
            uptime_seconds < 90.0
            or (window and window[-1]["uptimeSeconds"] < 90.0)
            or (window and uptime_seconds < window[-1]["uptimeSeconds"])
        ):
            window.clear()

        cutoff_ms = now_ms - ANOMALY_WINDOW_MS
        window[:] = [sample for sample in window if sample["timestampMs"] >= cutoff_ms]
        window.append({
            "timestampMs": now_ms,
            "featureVector": [float(value) for value in feature_vector],
            "uptimeSeconds": uptime_seconds,
        })
        rolling_mean = np.mean(
            [sample["featureVector"] for sample in window],
            axis=0,
        )
        return [float(value) for value in rolling_mean]

    @staticmethod
    def _maturity_score_from_history(
        history: List[Dict[str, Any]], now_ms: Optional[int] = None
    ) -> float:
        current_time_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        window_start_ms = current_time_ms - MATURITY_TIER_WINDOW_MS
        window = [
            point
            for point in history
            if int(point.get("timestampMs", 0)) >= window_start_ms
        ]
        return round(
            sum(float(point.get("overallPScore", 0.0)) for point in window)
            / max(1, len(window)),
            1,
        )

    # Validates 5-component weighting matrix mathematically via Saaty's Analytic Hierarchy Process (AHP),
    # verifying that the Consistency Ratio (CR) remains below the strict 0.10 threshold (RI = 1.12 for n = 5).
    @staticmethod
    def compute_ahp_validation(
        w_drift: float = 4.0 / 15.0,
        w_fanout: float = 3.0 / 15.0,
        w_throughput: float = 3.0 / 15.0,
        w_resource: float = 2.0 / 15.0,
        w_anomaly: float = 3.0 / 15.0,
        a12: Optional[float] = None,
        a13: Optional[float] = None,
        a14: Optional[float] = None,
        a15: Optional[float] = None,
        a23: Optional[float] = None,
        a24: Optional[float] = None,
        a25: Optional[float] = None,
        a34: Optional[float] = None,
        a35: Optional[float] = None,
        a45: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Computes Saaty's Analytic Hierarchy Process (AHP) 5x5 Pairwise Comparison Matrix,
        Principal Eigenvector priority weights, Principal Eigenvalue (lambda_max),
        Consistency Index (CI), and Consistency Ratio (CR < 0.10, RI = 1.12 for n=5).
        Criteria order:
          C1: Historical Latency Drift (4% / 15%)
          C2: Call-Tree Fan-Out (3% / 15%)
          C3: Throughput Efficiency (3% / 15%)
          C4: Resource Efficiency (2% / 15%)
          C5: ML Anomaly Detection (3% / 15%)
        """
        raw_w = np.array(
            [w_drift, w_fanout, w_throughput, w_resource, w_anomaly], dtype=float
        )
        raw_w = np.maximum(0.0, raw_w)
        total = max(1e-6, float(np.sum(raw_w)))
        target_w = raw_w / total

        explicit_pairs = {
            (0, 1): a12,
            (0, 2): a13,
            (0, 3): a14,
            (0, 4): a15,
            (1, 2): a23,
            (1, 3): a24,
            (1, 4): a25,
            (2, 3): a34,
            (2, 4): a35,
            (3, 4): a45,
        }
        has_explicit = any(val is not None for val in explicit_pairs.values())

        n = 5
        matrix = np.ones((n, n), dtype=float)
        judgments_out: Dict[str, float] = {}
        for i in range(n):
            for j in range(i + 1, n):
                override_val = explicit_pairs.get((i, j))
                if override_val is not None:
                    val = float(np.clip(override_val, 1.0 / 9.0, 9.0))
                else:
                    val = _snap_to_saaty_scale(target_w[i] / max(1e-4, target_w[j]))
                matrix[i, j] = round(val, 3)
                matrix[j, i] = round(1.0 / val, 3)
                judgments_out[f"a{i + 1}{j + 1}"] = round(val, 3)

        eigvals, eigvecs = np.linalg.eig(matrix)
        max_idx = int(np.argmax(np.real(eigvals)))
        lambda_max = float(np.real(eigvals[max_idx]))

        if has_explicit:
            principal_vec = np.abs(np.real(eigvecs[:, max_idx]))
            vec_sum = float(np.sum(principal_vec))
            w = principal_vec / vec_sum if vec_sum > 0 else target_w
        else:
            w = target_w

        ci = max(0.0, (lambda_max - n) / (n - 1))
        ri_5 = 1.12  # Saaty Random Index for n=5
        cr = ci / ri_5

        # Normalize rounded weights so they sum cleanly to 1.000
        rounded = [round(float(val), 4) for val in w]
        drift_w, fanout_w, throughput_w, resource_w, anomaly_w = rounded
        diff = round(1.0 - sum(rounded), 4)
        drift_w = round(drift_w + diff, 4)

        norm_weights = {
            "drift": drift_w,
            "fanout": fanout_w,
            "throughput": throughput_w,
            "resource": resource_w,
            "anomaly": anomaly_w,
        }
        criteria_labels = [
            "Historical Latency Drift (C1 · 4%)",
            "Call-Tree Fan-Out (C2 · 3%)",
            "Throughput Efficiency (C3 · 3%)",
            "Resource Efficiency (C4 · 2%)",
            "Isolation Forest ML Anomaly (C5 · 3%)",
        ]

        return {
            "criteria": criteria_labels,
            "labels": criteria_labels,
            "normalizedWeights": norm_weights,
            "weights": norm_weights,
            "rubricPercentOfOverall": {
                k: round(v * 15.0, 2) for k, v in norm_weights.items()
            },
            "pairwiseJudgments": judgments_out,
            "pairwiseMatrix": matrix.tolist(),
            "lambdaMax": round(lambda_max, 4),
            "consistencyIndexCI": round(ci, 4),
            "consistencyIndex": round(ci, 4),
            "randomIndexRI": ri_5,
            "randomIndex": ri_5,
            "consistencyRatioCR": round(cr, 4),
            "consistencyRatio": round(cr, 4),
            "isConsistent": bool(cr < 0.10),
            "threshold": 0.10,
        }

    # Sub-Component 3: Throughput Efficiency (3% of OP / 20% of P-Score)
    # Evaluates current request processing capacity & error-adjusted successful RPS vs baseline RPS.
    # Deliberately excludes latency metrics to prevent overlap with Latency Drift.
    @staticmethod
    def compute_throughput_efficiency(
        observed_rps: float,
        baseline_rps: float,
        error_rate: float = 0.0,
    ) -> Dict[str, Any]:
        safe_rps = max(0.0, float(observed_rps))
        safe_err = min(1.0, max(0.0, float(error_rate)))
        successful_rps = safe_rps * (1.0 - safe_err)
        effective_baseline = max(0.0, float(baseline_rps))

        if safe_rps <= 0.0 and effective_baseline <= 0.0:
            penalty = min(1.0, safe_err) if safe_err > 0.0 else 0.0
            retention_ratio = 1.0 - penalty
        elif effective_baseline <= 0.0:
            penalty = safe_err
            retention_ratio = 1.0 - penalty
        else:
            retention_ratio = min(1.0, successful_rps / effective_baseline)
            penalty = min(1.0, max(0.0, (effective_baseline - successful_rps) / effective_baseline))

        penalty = round(penalty, 3)
        if penalty >= 0.70:
            level = "CRITICAL_DROP"
        elif penalty >= 0.40:
            level = "DEGRADED"
        elif penalty >= 0.15:
            level = "MODERATE_DROP"
        else:
            level = "OPTIMAL"

        return {
            "throughputScore": penalty,
            "throughputLevel": level,
            "observedRps": round(safe_rps, 2),
            "successfulRps": round(successful_rps, 2),
            "baselineRps": round(effective_baseline, 2),
            "errorRate": round(safe_err, 4),
            "capacityRetentionPct": round(retention_ratio * 100.0, 1),
        }

    # Sub-Component 4: Resource Efficiency (2% of OP / 13.3% of P-Score)
    # Evaluates current CPU & memory utilization efficiency and per-request resource cost
    # (distinct from Scalability's Resource Elasticity which measures HPA adaptation to load growth).
    @staticmethod
    def compute_resource_efficiency(
        cpu_millicores: float,
        memory_mb: float,
        observed_rps: float,
        cpu_limit_millicores: float = 1000.0,
        memory_limit_mb: float = 512.0,
    ) -> Dict[str, Any]:
        safe_cpu = max(0.0, float(cpu_millicores))
        safe_mem = max(0.0, float(memory_mb))
        safe_rps = max(0.0, float(observed_rps))

        cpu_util = min(1.0, safe_cpu / max(1.0, float(cpu_limit_millicores)))
        mem_util = min(1.0, safe_mem / max(1.0, float(memory_limit_mb)))
        util_penalty = 0.5 * cpu_util + 0.5 * mem_util

        if safe_rps > 0.0:
            cpu_per_req = safe_cpu / safe_rps  # millicores per RPS
            mem_per_req = safe_mem / safe_rps  # MB per RPS
            # Budget reference: 10.0m CPU/RPS and 5.0MB RAM/RPS represent saturated per-request cost
            cpu_cost_norm = min(1.0, cpu_per_req / 10.0)
            mem_cost_norm = min(1.0, mem_per_req / 5.0)
            cost_penalty = 0.5 * cpu_cost_norm + 0.5 * mem_cost_norm
            penalty = min(1.0, max(0.0, 0.5 * util_penalty + 0.5 * cost_penalty))
        else:
            cpu_per_req = 0.0
            mem_per_req = 0.0
            cost_penalty = 0.0
            penalty = min(1.0, max(0.0, util_penalty))

        penalty = round(penalty, 3)
        if penalty >= 0.70:
            level = "SATURATED"
        elif penalty >= 0.45:
            level = "INEFFICIENT"
        elif penalty >= 0.20:
            level = "MODERATE"
        else:
            level = "EFFICIENT"

        return {
            "resourceScore": penalty,
            "resourceLevel": level,
            "cpuUtilizationPct": round(cpu_util * 100.0, 1),
            "memoryUtilizationPct": round(mem_util * 100.0, 1),
            "cpuPerRequestMillicores": round(cpu_per_req, 3),
            "memoryPerRequestMB": round(mem_per_req, 3),
            "utilizationPenalty": round(util_penalty, 3),
            "perRequestCostPenalty": round(cost_penalty, 3),
        }

    # Computes Tail-Latency amplification (P99/P95) and Application Performance Index (Apdex)
    # assessing user satisfaction against target latency (50ms) and frustration threshold (200ms).
    @staticmethod
    def compute_apdex_and_tail(
        avg_lat_ms: float, p95_lat_ms: float, p99_lat_ms: float, error_count: int = 0
    ) -> Dict[str, Any]:
        """
        Computes Tail-Latency Amplification Ratio (P99 / P95) and Apdex Score (T = 50ms, 4T = 200ms).
        """
        effective_p95 = max(0.5, p95_lat_ms if p95_lat_ms > 0 else avg_lat_ms)
        effective_p99 = max(effective_p95, p99_lat_ms if p99_lat_ms > 0 else effective_p95)
        tail_ratio = (
            round(effective_p99 / effective_p95, 2)
            if p95_lat_ms > 0 or avg_lat_ms > 0
            else 1.0
        )

        # Apdex calculation with Target T = 50ms, Frustration 4T = 200ms
        T = 50.0
        if avg_lat_ms <= 0 and p95_lat_ms <= 0:
            apdex = 0.0
        else:
            if effective_p99 <= T:
                satisfied_ratio = 0.99
                tolerating_ratio = 0.01
            elif effective_p95 <= T:
                satisfied_ratio = 0.95
                tolerating_ratio = 0.04 if effective_p99 <= 4 * T else 0.02
            elif avg_lat_ms <= T:
                satisfied_ratio = max(0.50, 1.0 - (effective_p95 - T) / (3 * T) * 0.45)
                tolerating_ratio = max(0.10, 1.0 - satisfied_ratio - 0.05)
            else:
                satisfied_ratio = max(0.05, 0.50 * (T / max(T, avg_lat_ms)))
                tolerating_ratio = max(0.10, 0.45 * (4 * T / max(4 * T, effective_p95)))

            error_penalty = min(0.5, error_count * 0.05)
            apdex = max(
                0.0, min(1.0, satisfied_ratio + 0.5 * tolerating_ratio - error_penalty)
            )

        apdex = round(apdex, 3)
        if apdex >= 0.94:
            rating = "EXCELLENT"
        elif apdex >= 0.85:
            rating = "GOOD"
        elif apdex >= 0.70:
            rating = "FAIR"
        else:
            rating = "POOR"

        return {
            "tailLatencyRatio": tail_ratio,
            "apdexScore": apdex,
            "apdexRating": rating,
            "apdexThresholdMs": 50.0,
        }

    # Categorizes the 0-100 P-Score into four standardized enterprise maturity tiers:
    # Level 1 Foundational, Level 2 Developing, Level 3 Tuned, and Level 4 Optimized.
    @staticmethod
    def map_score_to_tier(p_score: float) -> Dict[str, Any]:
        if p_score >= 85.0:
            return {
                "level": 4,
                "tier": "Level 4: Optimized (Proactive & Self-Optimizing)",
                "shortLabel": "Level 4: Optimized",
                "summary": "Sub-millisecond drift stability, well-attenuated call trees, and zero ML runtime anomalies.",
            }
        if p_score >= 70.0:
            return {
                "level": 3,
                "tier": "Level 3: Resilient & Tuned (Managed)",
                "shortLabel": "Level 3: Resilient & Tuned",
                "summary": "Healthy latency baselines with moderate synchronous fan-out couplings.",
            }
        if p_score >= 50.0:
            return {
                "level": 2,
                "tier": "Level 2: Developing (Reactive)",
                "shortLabel": "Level 2: Developing",
                "summary": "Noticeable call-tree amplification or latency drift requiring targeted caching or indexing.",
            }
        return {
            "level": 1,
            "tier": "Level 1: Foundational (Unoptimized / High Risk)",
            "shortLabel": "Level 1: Foundational",
            "summary": "Severe latency regression, deep synchronous N+1 fan-out, or active resource saturation.",
        }

    # Evaluates context-specific rules (DB indexing, Redis caching, container footprint)
    # and projects quantifiable point gains for both individual services and the cluster.
    def evaluate_service_recommendations(
        self,
        service_id: str,
        drift_data: Dict[str, Any],
        fanout_data: Dict[str, Any],
        anomaly_res: Dict[str, Any],
        prom_metrics: Dict[str, Any],
        weights: Dict[str, float],
        active_service_count: int,
        throughput_info: Optional[Dict[str, Any]] = None,
        resource_info: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        recommendations: List[Dict[str, Any]] = []

        drift_score = float(drift_data.get("driftScore") or 0.0)
        live_p95 = float(
            drift_data.get("liveP95LatencyMs") or prom_metrics.get("p95LatencyMs") or 0.0
        )
        baseline_p95 = float(drift_data.get("historicalBaselineMs") or 0.0)

        fanout_score = float(fanout_data.get("attenuatedFanOutScore") or 0.0)
        direct_fanout = int(fanout_data.get("directFanOutCount") or 0)
        max_depth = int(fanout_data.get("maxDependencyDepth") or 1)
        exec_pattern = str(fanout_data.get("executionPattern") or "SINGLE")
        seq_ratio = float(fanout_data.get("sequentialRatio") or 0.0)
        downstream = fanout_data.get("downstreamServices") or []
        topology = fanout_data.get("callTreeTopology") or []

        anomaly_score = float(anomaly_res.get("anomaly_score") or 0.0)
        cpu_m = float(prom_metrics.get("cpuUsageMillicores") or 0.0)
        mem_mb = float(prom_metrics.get("memoryUsageMB") or 0.0)

        db_nodes = [
            n
            for n in topology
            if "database" in str(n.get("role", "")).lower()
            or "persistence" in str(n.get("role", "")).lower()
            or "mongo" in str(n.get("serviceId", "")).lower()
            or "postgres" in str(n.get("serviceId", "")).lower()
        ]
        max_db_node = max(
            db_nodes, key=lambda n: float(n.get("spanDurationMs") or 0.0), default=None
        )
        db_latency_ms = (
            float(max_db_node.get("spanDurationMs") or 0.0) if max_db_node else 0.0
        )
        db_name = str(max_db_node.get("serviceId")) if max_db_node else f"{service_id}-db"

        n_svcs = max(1, active_service_count)

        # Rule 1: Database Indexing & Query Optimization
        if drift_score >= 0.15 or db_latency_ms >= 20.0 or live_p95 >= 30.0:
            eff_drift = max(drift_score, min(0.35, db_latency_ms / 400.0))
            svc_gain = round(eff_drift * 0.65 * weights["drift"] * 100.0, 2)
            svc_gain = max(1.5, svc_gain)
            cluster_gain = round(svc_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-DB-01",
                    "ruleId": "REC-DB-01",
                    "serviceId": service_id,
                    "category": "DATABASE_INDEXING",
                    "title": f"Add Compound Indexing & Connection Pooling on {db_name}",
                    "impact": "HIGH"
                    if (drift_score >= 0.4 or db_latency_ms >= 45.0)
                    else "MEDIUM",
                    "effort": "MEDIUM",
                    "description": (
                        f"Downstream persistence node '{db_name}' recorded {db_latency_ms:.1f}ms span duration "
                        f"(Service P95={live_p95:.1f}ms vs Baseline={baseline_p95:.1f}ms). "
                        "Adding compound indexes on high-cardinality filter fields reduces sequential collection scans."
                    ),
                    "expectedPScoreImprovement": f"+{svc_gain:.1f} pts on {service_id}",
                    "projectedServiceDeltaPts": svc_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"DB Node: {db_name} ({db_latency_ms:.1f}ms) | P95: {live_p95:.1f}ms | DriftScore: {drift_score:.3f}"
                    ),
                }
            )

        # Rule 2: Redis / In-Memory Tiered Caching & Parallel Promise.all Decoupling
        if direct_fanout >= 1 and (fanout_score >= 0.15 or max_depth >= 2 or exec_pattern == "SEQUENTIAL_N_PLUS_1"):
            ds_list = ", ".join(downstream) if downstream else "downstream nodes"
            reduction_factor = 0.65 if exec_pattern == "SEQUENTIAL_N_PLUS_1" else 0.55
            svc_gain = round(fanout_score * reduction_factor * weights["fanout"] * 100.0, 2)
            svc_gain = max(2.0, svc_gain)
            cluster_gain = round(svc_gain / n_svcs, 2)
            pattern_desc = (
                f"Detected sequential N+1 waterfall execution ({seq_ratio * 100:.0f}% non-overlapping spans); "
                "parallelizing independent downstream calls with Promise.all and Redis read-through caching eliminates serial blocking."
                if exec_pattern == "SEQUENTIAL_N_PLUS_1"
                else "Caching frequent read payloads in Redis eliminates redundant synchronous hops."
            )
            recommendations.append(
                {
                    "id": f"{service_id}-REC-CACHE-02",
                    "ruleId": "REC-CACHE-02",
                    "serviceId": service_id,
                    "category": "REDIS_CACHING",
                    "title": (
                        f"Parallelize Sequential N+1 Fan-Out & Add Redis Cache on {service_id}"
                        if exec_pattern == "SEQUENTIAL_N_PLUS_1"
                        else f"Introduce Redis Read-Through Cache for {service_id} Fan-Out"
                    ),
                    "impact": "HIGH" if (fanout_score >= 0.35 or exec_pattern == "SEQUENTIAL_N_PLUS_1") else "MEDIUM",
                    "effort": "LOW",
                    "description": (
                        f"'{service_id}' makes {direct_fanout} direct synchronous calls ({ds_list}) across "
                        f"call-tree depth {max_depth}. {pattern_desc}"
                    ),
                    "expectedPScoreImprovement": f"+{svc_gain:.1f} pts on {service_id}",
                    "projectedServiceDeltaPts": svc_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"Direct Fan-Out: {direct_fanout} ({ds_list}) | Mode: {exec_pattern} | Depth: {max_depth} | FanOutScore: {fanout_score:.3f}"
                    ),
                }
            )

        # Rule 3: Container Base-Image & HPA Autoscaling Optimization
        if anomaly_score >= 0.15 or mem_mb >= 45.0 or cpu_m >= 250.0:
            eff_anom = max(anomaly_score, 0.18)
            svc_gain = round(eff_anom * 0.70 * weights["anomaly"] * 100.0, 2)
            svc_gain = max(1.2, svc_gain)
            cluster_gain = round(svc_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-OPT-03",
                    "ruleId": "REC-OPT-03",
                    "serviceId": service_id,
                    "category": "CONTAINER_BASE_IMAGE",
                    "title": f"Optimize Container Footprint & HPA Thresholds for {service_id}",
                    "impact": "HIGH" if anomaly_score >= 0.5 else "MEDIUM",
                    "effort": "MEDIUM",
                    "description": (
                        f"Live container footprint is {mem_mb:.1f} MB RAM / {cpu_m:.1f}m CPU (ML Anomaly Score={anomaly_score:.3f}). "
                        "Migrating to slim/distroless base images and tuning HPA target CPU to 65% reduces spin-up lag."
                    ),
                    "expectedPScoreImprovement": f"+{svc_gain:.1f} pts on {service_id}",
                    "projectedServiceDeltaPts": svc_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"RAM: {mem_mb:.1f}MB | CPU: {cpu_m:.1f}m | Isolation Forest Score: {anomaly_score:.3f}"
                    ),
                }
            )

        # Rule 4: Throughput Efficiency & Concurrency Pipeline Tuning
        thru_score = float((throughput_info or {}).get("throughputScore") or 0.0)
        obs_rps = float((throughput_info or {}).get("observedRps") or 0.0)
        base_rps = float((throughput_info or {}).get("baselineRps") or 0.0)
        if thru_score >= 0.15:
            svc_gain = round(thru_score * 0.65 * weights.get("throughput", 0.20) * 100.0, 2)
            svc_gain = max(1.5, svc_gain)
            cluster_gain = round(svc_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-THRU-04",
                    "ruleId": "REC-THRU-04",
                    "serviceId": service_id,
                    "category": "THROUGHPUT_OPTIMIZATION",
                    "title": f"Increase Worker Concurrency & Keep-Alive Pooling on {service_id}",
                    "impact": "HIGH" if thru_score >= 0.40 else "MEDIUM",
                    "effort": "LOW",
                    "description": (
                        f"Effective successful throughput dropped to {obs_rps:.1f} RPS against baseline {base_rps:.1f} RPS "
                        f"(Throughput Penalty={thru_score:.3f}). Tuning HTTP keep-alive pools, async worker concurrency, and backpressure queues restores capacity."
                    ),
                    "expectedPScoreImprovement": f"+{svc_gain:.1f} pts on {service_id}",
                    "projectedServiceDeltaPts": svc_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"Live RPS: {obs_rps:.1f} | Baseline RPS: {base_rps:.1f} | ThroughputScore: {thru_score:.3f}"
                    ),
                }
            )

        # Rule 5: Per-Request CPU & Memory Resource Efficiency
        res_score = float((resource_info or {}).get("resourceScore") or 0.0)
        cpu_per_req = float((resource_info or {}).get("cpuPerRequestMillicores") or 0.0)
        mem_per_req = float((resource_info or {}).get("memoryPerRequestMB") or 0.0)
        if res_score >= 0.35:
            svc_gain = round(res_score * 0.60 * weights.get("resource", 0.1333) * 100.0, 2)
            svc_gain = max(1.0, svc_gain)
            cluster_gain = round(svc_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-RES-05",
                    "ruleId": "REC-RES-05",
                    "serviceId": service_id,
                    "category": "RESOURCE_EFFICIENCY",
                    "title": f"Reduce Per-Request CPU & Memory Footprint on {service_id}",
                    "impact": "HIGH" if res_score >= 0.60 else "MEDIUM",
                    "effort": "MEDIUM",
                    "description": (
                        f"Resource efficiency penalty is {res_score:.3f} ({cpu_per_req:.2f}m CPU/RPS, {mem_per_req:.2f}MB RAM/RPS). "
                        "Profiling hot serialization paths, pooling buffers, and right-sizing container limits improves throughput-per-core efficiency."
                    ),
                    "expectedPScoreImprovement": f"+{svc_gain:.1f} pts on {service_id}",
                    "projectedServiceDeltaPts": svc_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"CPU/Req: {cpu_per_req:.2f}m | RAM/Req: {mem_per_req:.2f}MB | ResourceScore: {res_score:.3f}"
                    ),
                }
            )

        return recommendations

    # Executes end-to-end cluster performance evaluation: aggregates drift, fan-out, and anomaly
    # scores across active services, computes the composite P-Score, and generates prescriptive remediations.
    def evaluate_cluster_pscore(
        self,
        requested_services: Optional[List[str]] = None,
        latest_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        custom_weights: Optional[Dict[str, float]] = None,
        pairwise_judgments: Optional[Dict[str, Optional[float]]] = None,
    ) -> Dict[str, Any]:
        start_t = time.perf_counter()

        if self.sync_to_collector and not self._mongo_history_synced:
            self._sync_history_from_mongo()

        w_drift = float((custom_weights or {}).get("drift", self.default_weights["drift"]))
        w_fanout = float((custom_weights or {}).get("fanout", self.default_weights["fanout"]))
        w_throughput = float((custom_weights or {}).get("throughput", self.default_weights["throughput"]))
        w_resource = float((custom_weights or {}).get("resource", self.default_weights["resource"]))
        w_anomaly = float((custom_weights or {}).get("anomaly", self.default_weights["anomaly"]))
        pw = pairwise_judgments or {}
        ahp_info = self.compute_ahp_validation(
            w_drift,
            w_fanout,
            w_throughput,
            w_resource,
            w_anomaly,
            a12=pw.get("a12"),
            a13=pw.get("a13"),
            a14=pw.get("a14"),
            a15=pw.get("a15"),
            a23=pw.get("a23"),
            a24=pw.get("a24"),
            a25=pw.get("a25"),
            a34=pw.get("a34"),
            a35=pw.get("a35"),
            a45=pw.get("a45"),
        )
        weights = ahp_info["normalizedWeights"]

        # 1. Discover active services
        services: List[str] = []
        discovery = self._fetch_json("/api/telemetry/discovered-services") or {}
        if requested_services:
            services = [s.strip() for s in requested_services if s.strip()]
        else:
            app_svcs = discovery.get("applicationServices") or []
            all_svcs = discovery.get("allServices") or []
            services = app_svcs if app_svcs else all_svcs

        if not services:
            return {
                "engine": "Python FastAPI Composite P-Score & Recommendation Engine",
                "evaluatedAt": int(time.time() * 1000),
                "overallPScore": 0.0,
                "maturityScore": 0.0,
                "maturityTier": self.map_score_to_tier(0.0),
                "weights": weights,
                "ahpValidation": ahp_info,
                "pScoreHistory": self.pscore_history,
                "serviceEvaluations": [],
                "recommendations": [],
            }

        query_str = urllib.parse.quote(",".join(services))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            fut_snap = executor.submit(self._fetch_json, f"/api/telemetry/snapshot?services={query_str}")
            fut_phase3 = executor.submit(self._fetch_json, f"/api/telemetry/phase3?services={query_str}")
            snap_resp = fut_snap.result() or {}
            phase3_resp = fut_phase3.result() or {}

        snapshots_map = {
            s.get("serviceId"): s
            for s in (snap_resp.get("snapshots") or [])
            if s.get("serviceId")
        }
        drift_map = {
            d.get("serviceId"): d
            for d in (phase3_resp.get("historicalDriftAnalysis") or [])
            if d.get("serviceId")
        }
        fanout_map = {
            f.get("serviceId"): f
            for f in (phase3_resp.get("fanOutTopologyAnalysis") or [])
            if f.get("serviceId")
        }

        service_evaluations: List[Dict[str, Any]] = []
        all_recommendations: List[Dict[str, Any]] = []
        active_count = max(1, len(services))

        for svc_id in services:
            snap = snapshots_map.get(svc_id) or {}
            prom = snap.get("prometheus") or {}
            loki = snap.get("loki") or {}
            k8s = snap.get("k8s") or {}

            drift_info = drift_map.get(svc_id) or {}
            fanout_info = fanout_map.get(svc_id) or {}

            raw_k8s_uptime = k8s.get("uptimeSeconds")
            k8s_source_ok = bool((snap.get("sources") or {}).get("kubernetes"))

            override = (latest_overrides or {}).get(svc_id)
            if (
                override
                and isinstance(override.get("feature_vector"), list)
                and len(override["feature_vector"]) == 4
            ):
                vec = override["feature_vector"]
                ov_uptime = override.get("pod_uptime_sec")
                if ov_uptime is not None:
                    uptime_sec = float(ov_uptime)
                elif raw_k8s_uptime is not None and (k8s_source_ok or float(raw_k8s_uptime) > 0):
                    uptime_sec = float(raw_k8s_uptime)
                else:
                    uptime_sec = 120.0
                rolling_vec = self._rolling_anomaly_vector(svc_id, vec, uptime_sec)
                anom_res = self.detector.predict(rolling_vec, uptime_sec)
            else:
                cpu_norm = min(
                    1.0, max(0.0, float(prom.get("cpuUsageMillicores") or 0.0) / 1000.0)
                )
                mem_norm = min(
                    1.0, max(0.0, float(prom.get("memoryUsageMB") or 0.0) / 512.0)
                )
                lat_norm = min(
                    1.0, max(0.0, float(prom.get("p95LatencyMs") or 0.0) / 200.0)
                )
                loki_err = float(loki.get("errorCount") or 0.0)
                loki_tot = float(loki.get("totalCount") or 0.0)
                err_norm = min(
                    1.0,
                    max(
                        0.0,
                        (loki_err / loki_tot) if loki_tot > 0 else (loki_err / 10.0),
                    ),
                )
                if raw_k8s_uptime is not None and (k8s_source_ok or float(raw_k8s_uptime) > 0):
                    uptime_sec = float(raw_k8s_uptime)
                else:
                    uptime_sec = 120.0
                vec = [
                    round(cpu_norm, 3),
                    round(mem_norm, 3),
                    round(lat_norm, 3),
                    round(err_norm, 3),
                ]
                rolling_vec = self._rolling_anomaly_vector(svc_id, vec, uptime_sec)
                anom_res = self.detector.predict(rolling_vec, uptime_sec)

            drift_score = round(
                min(1.0, max(0.0, float(drift_info.get("driftScore") or 0.0))), 3
            )
            fanout_score = round(
                min(
                    1.0,
                    max(0.0, float(fanout_info.get("attenuatedFanOutScore") or 0.0)),
                ),
                3,
            )
            anomaly_score = round(
                min(1.0, max(0.0, float(anom_res.get("anomaly_score") or 0.0))), 3
            )

            # Sub-Component 3: Throughput Efficiency (3% / 15% -> 20% of P-Score)
            obs_rps = float(prom.get("rps") or 0.0)
            if override and isinstance(override.get("prediction"), dict):
                obs_rps = max(obs_rps, float(override["prediction"].get("live_rps") or 0.0))
            loki_err_cnt = float(loki.get("errorCount") or 0.0)
            loki_tot_cnt = float(loki.get("totalCount") or 0.0)
            live_err_rate = min(
                1.0,
                max(
                    0.0,
                    (loki_err_cnt / loki_tot_cnt)
                    if loki_tot_cnt > 0
                    else (loki_err_cnt / 10.0),
                ),
            )
            if override and isinstance(override.get("feature_vector"), list) and len(override["feature_vector"]) == 4:
                live_err_rate = max(live_err_rate, float(override["feature_vector"][3]))

            prev_base_rps = self.throughput_baselines.get(svc_id, 0.0)
            if obs_rps > 0.0:
                if prev_base_rps <= 0.0:
                    self.throughput_baselines[svc_id] = obs_rps
                elif live_err_rate < 0.05 and obs_rps > prev_base_rps:
                    self.throughput_baselines[svc_id] = obs_rps
            baseline_rps = self.throughput_baselines.get(svc_id, obs_rps)
            throughput_info = self.compute_throughput_efficiency(
                obs_rps, baseline_rps, live_err_rate
            )
            throughput_score = float(throughput_info["throughputScore"])

            # Sub-Component 4: Resource Efficiency (2% / 15% -> 13.3% of P-Score)
            cpu_m_val = float(prom.get("cpuUsageMillicores") or 0.0)
            mem_mb_val = float(prom.get("memoryUsageMB") or 0.0)
            if override and isinstance(override.get("feature_vector"), list) and len(override["feature_vector"]) == 4:
                cpu_m_val = max(cpu_m_val, float(override["feature_vector"][0]) * 1000.0)
                mem_mb_val = max(mem_mb_val, float(override["feature_vector"][1]) * 512.0)
            resource_info = self.compute_resource_efficiency(
                cpu_m_val, mem_mb_val, obs_rps
            )
            resource_score = float(resource_info["resourceScore"])

            drift_penalty = drift_score * weights["drift"]
            fanout_penalty = fanout_score * weights["fanout"]
            throughput_penalty = throughput_score * weights["throughput"]
            resource_penalty = resource_score * weights["resource"]
            anomaly_penalty = anomaly_score * weights["anomaly"]
            total_penalty = (
                drift_penalty
                + fanout_penalty
                + throughput_penalty
                + resource_penalty
                + anomaly_penalty
            )

            p_score = round(max(0.0, min(100.0, 100.0 * (1.0 - total_penalty))), 1)
            tier_info = self.map_score_to_tier(p_score)

            avg_lat = float(prom.get("avgResponseTimeMs") or 0.0)
            p95_lat = float(prom.get("p95LatencyMs") or 0.0)
            p99_lat = float(prom.get("p99LatencyMs") or 0.0)
            err_cnt = int(loki.get("errorCount") or 0)
            apdex_tail = self.compute_apdex_and_tail(avg_lat, p95_lat, p99_lat, err_cnt)

            recs = self.evaluate_service_recommendations(
                svc_id,
                drift_info,
                fanout_info,
                anom_res,
                prom,
                weights,
                active_count,
                throughput_info=throughput_info,
                resource_info=resource_info,
            )
            all_recommendations.extend(recs)

            has_telemetry = bool(
                drift_info.get("hasTelemetry")
                or fanout_info.get("hasTelemetry")
                or prom.get("cpuUsageMillicores", 0) > 0
                or prom.get("memoryUsageMB", 0) > 0
                or prom.get("avgResponseTimeMs", 0) > 0
                or k8s.get("podReplicaCount", 0) > 0
                or k8s.get("uptimeSeconds", 0) > 0
                or svc_id in snapshots_map
            )

            service_evaluations.append(
                {
                    "serviceId": svc_id,
                    "hasTelemetry": has_telemetry,
                    "pScore": p_score,
                    "maturityTier": tier_info,
                    "apdexAndTail": apdex_tail,
                    "signals": {
                        "driftScore": drift_score,
                        "driftLevel": drift_info.get("driftLevel", "NO_DRIFT"),
                        "liveP95LatencyMs": float(
                            drift_info.get("liveP95LatencyMs") or p95_lat
                        ),
                        "historicalBaselineMs": float(
                            drift_info.get("historicalBaselineMs") or 0.0
                        ),
                        "fanOutScore": fanout_score,
                        "fanOutLevel": fanout_info.get("fanOutLevel", "LOW"),
                        "directFanOutCount": int(
                            fanout_info.get("directFanOutCount") or 0
                        ),
                        "maxDependencyDepth": int(
                            fanout_info.get("maxDependencyDepth") or 1
                        ),
                        "executionPattern": fanout_info.get("executionPattern", "SINGLE"),
                        "sequentialRatio": float(fanout_info.get("sequentialRatio") or 0.0),
                        "isApiGateway": bool(fanout_info.get("isApiGateway")),
                        "attenuationFactor": float(
                            fanout_info.get("attenuationFactor") or 1.0
                        ),
                        "throughputScore": throughput_score,
                        "throughputLevel": throughput_info["throughputLevel"],
                        "observedRps": throughput_info["observedRps"],
                        "successfulRps": throughput_info["successfulRps"],
                        "baselineRps": throughput_info["baselineRps"],
                        "capacityRetentionPct": throughput_info["capacityRetentionPct"],
                        "resourceScore": resource_score,
                        "resourceLevel": resource_info["resourceLevel"],
                        "cpuUtilizationPct": resource_info["cpuUtilizationPct"],
                        "memoryUtilizationPct": resource_info["memoryUtilizationPct"],
                        "cpuPerRequestMillicores": resource_info["cpuPerRequestMillicores"],
                        "memoryPerRequestMB": resource_info["memoryPerRequestMB"],
                        "anomalyScore": anomaly_score,
                        "isAnomaly": bool(anom_res.get("is_anomaly")),
                        "prefiltered": bool(anom_res.get("prefiltered")),
                        "featureAttributions": anom_res.get("feature_attributions"),
                    },
                    "penalties": {
                        "driftPenaltyPts": round(drift_penalty * 100.0, 2),
                        "fanOutPenaltyPts": round(fanout_penalty * 100.0, 2),
                        "throughputPenaltyPts": round(throughput_penalty * 100.0, 2),
                        "resourcePenaltyPts": round(resource_penalty * 100.0, 2),
                        "anomalyPenaltyPts": round(anomaly_penalty * 100.0, 2),
                        "totalPenaltyPts": round(total_penalty * 100.0, 2),
                    },
                    "rawMetrics": {
                        "cpuUsageMillicores": cpu_m_val,
                        "memoryUsageMB": mem_mb_val,
                        "avgResponseTimeMs": avg_lat,
                        "p95LatencyMs": p95_lat,
                        "p99LatencyMs": p99_lat,
                        "rps": obs_rps,
                        "uptimeSeconds": round(uptime_sec, 1),
                    },
                }
            )

        active_evals = [e for e in service_evaluations if e["hasTelemetry"]]
        if active_evals:
            overall_p_score = round(
                sum(e["pScore"] for e in active_evals) / len(active_evals), 1
            )
            avg_drift_score = round(
                sum(e["signals"]["driftScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_fanout_score = round(
                sum(e["signals"]["fanOutScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_throughput_score = round(
                sum(e["signals"]["throughputScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_resource_score = round(
                sum(e["signals"]["resourceScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_anomaly_score = round(
                sum(e["signals"]["anomalyScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            cluster_apdex = round(
                sum(e["apdexAndTail"]["apdexScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            cluster_tail_ratio = round(
                sum(e["apdexAndTail"]["tailLatencyRatio"] for e in active_evals)
                / len(active_evals),
                2,
            )
        else:
            overall_p_score = 0.0
            avg_drift_score = 0.0
            avg_fanout_score = 0.0
            avg_throughput_score = 0.0
            avg_resource_score = 0.0
            avg_anomaly_score = 0.0
            cluster_apdex = 0.0
            cluster_tail_ratio = 1.0

        drift_health = round(100.0 * (1.0 - avg_drift_score), 1)
        fanout_health = round(100.0 * (1.0 - avg_fanout_score), 1)
        throughput_health = round(100.0 * (1.0 - avg_throughput_score), 1)
        resource_health = round(100.0 * (1.0 - avg_resource_score), 1)
        anomaly_health = round(100.0 * (1.0 - avg_anomaly_score), 1)

        history_records = self._record_pscore_snapshot(
            overall_p_score,
            drift_health,
            fanout_health,
            anomaly_health,
            cluster_apdex,
            throughput_health=throughput_health,
            resource_health=resource_health,
        )
        maturity_score = self._maturity_score_from_history(history_records)

        eval_ms = round((time.perf_counter() - start_t) * 1000.0, 2)

        return {
            "engine": "Python 3.11 FastAPI 5-Component Composite P-Score, AHP & XAI Recommendation Engine",
            "evaluatedAt": int(time.time() * 1000),
            "evaluationLatencyMs": eval_ms,
            "overallPScore": overall_p_score,
            "maturityScore": maturity_score,
            "maturityTier": self.map_score_to_tier(maturity_score),
            "weights": weights,
            "opAssessmentRubric": {
                "performanceTotalPct": sum(PERF_RUBRIC_WEIGHTS.values()),
                "scalabilityTotalPct": sum(SCALABILITY_RUBRIC_WEIGHTS.values()),
                "combinedTotalPct": sum(PERF_RUBRIC_WEIGHTS.values()) + sum(SCALABILITY_RUBRIC_WEIGHTS.values()),
                "performanceSubComponents": PERF_RUBRIC_WEIGHTS,
                "scalabilitySubComponents": SCALABILITY_RUBRIC_WEIGHTS,
            },
            "ahpValidation": ahp_info,
            "clusterApdex": {
                "apdexScore": cluster_apdex,
                "tailLatencyRatio": cluster_tail_ratio,
                "rating": "EXCELLENT"
                if cluster_apdex >= 0.94
                else "GOOD"
                if cluster_apdex >= 0.85
                else "FAIR"
                if cluster_apdex >= 0.70
                else "POOR",
            },
            "clusterSubScores": {
                "driftHealthScore": drift_health,
                "fanOutHealthScore": fanout_health,
                "throughputHealthScore": throughput_health,
                "resourceHealthScore": resource_health,
                "anomalyHealthScore": anomaly_health,
                "avgDriftPenalty": avg_drift_score,
                "avgFanOutPenalty": avg_fanout_score,
                "avgThroughputPenalty": avg_throughput_score,
                "avgResourcePenalty": avg_resource_score,
                "avgAnomalyPenalty": avg_anomaly_score,
                "avgApdexScore": cluster_apdex,
                "avgTailLatencyRatio": cluster_tail_ratio,
            },
            "pScoreHistory": history_records,
            "discoveredServices": discovery,
            "serviceEvaluations": service_evaluations,
            "recommendations": all_recommendations,
        }
