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
from feature_normalizer import (
    CausalRollingCalibrator,
    FeatureNormalizer,
    get_default_normalizer,
)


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
SCALING_WINDOW_MS = 15 * 60 * 1000
CRITICAL_GATE_THRESHOLD = 0.80
CRITICAL_GATE_CAP = 50.0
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
    "scalingResponsiveness": 7.0,  # 7% of overall maturity -> 7/20 (35.0%) of S-Score
    "resourceElasticity": 6.0,     # 6% of overall maturity -> 6/20 (30.0%) of S-Score
    "scalingStability": 7.0,       # 7% of overall maturity -> 7/20 (35.0%) of S-Score
}


# Core evaluation engine that calculates 5-component composite P-Scores, 3-component S-Scores,
# combined 35% Operational Performance (OP) rollups, AHP consistency validation,
# throughput & resource efficiency, Apdex & tail-latency ratios, and remediation projections.
class PScoreAndRecommendationEngine:
    # Initializes 5-component P-Score weights (15% Performance rubric) and 3-component S-Score weights
    # (20% Scalability rubric: Scaling Responsiveness 7%, Resource Elasticity 6%, Scaling Stability 7%),
    # links the ML anomaly detector, and loads historical evaluation snapshots.
    def __init__(
        self,
        detector: AnomalyDetectionService,
        collector_url: str = "http://telemetry-collector:8787",
        history_path: Optional[str] = None,
        sync_to_collector: Optional[bool] = None,
        normalizer: Optional[FeatureNormalizer] = None,
    ):
        self.detector = detector
        self.collector_url = collector_url
        self.normalizer = normalizer or get_default_normalizer()
        self.causal_calibrator = CausalRollingCalibrator()
        total_rubric = sum(PERF_RUBRIC_WEIGHTS.values())
        self.default_weights = {
            k: round(v / total_rubric, 4) for k, v in PERF_RUBRIC_WEIGHTS.items()
        }
        total_scalability_rubric = sum(SCALABILITY_RUBRIC_WEIGHTS.values())
        self.default_scalability_weights = {
            k: round(v / total_scalability_rubric, 4)
            for k, v in SCALABILITY_RUBRIC_WEIGHTS.items()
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
        self.scaling_sample_windows: Dict[str, List[Dict[str, Any]]] = {}
        self.replica_baselines: Dict[str, int] = {}
        self.scalability_rps_baselines: Dict[str, float] = {}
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
        overall_sscore: Optional[float] = None,
        overall_op_score: Optional[float] = None,
        responsiveness_health: Optional[float] = None,
        elasticity_health: Optional[float] = None,
        stability_health: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if overall_pscore <= 0 and (overall_sscore is None or overall_sscore <= 0):
            return self.pscore_history

        now = time.time()
        if (
            not self.pscore_history
            or now - self._last_recorded_ts >= PSCORE_HISTORY_INTERVAL_SECONDS
        ):
            entry: Dict[str, Any] = {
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
            if overall_sscore is not None:
                entry["overallSScore"] = round(overall_sscore, 1)
            if overall_op_score is not None:
                entry["overallOpScore"] = round(overall_op_score, 1)
            if responsiveness_health is not None:
                entry["scalingResponsivenessHealthScore"] = round(responsiveness_health, 1)
            if elasticity_health is not None:
                entry["resourceElasticityHealthScore"] = round(elasticity_health, 1)
            if stability_health is not None:
                entry["scalingStabilityHealthScore"] = round(stability_health, 1)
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

    def _record_scaling_sample(
        self,
        service_id: str,
        pod_replica_count: int,
        hpa_trigger_events: int,
        observed_rps: float,
    ) -> Dict[str, Any]:
        now_ms = int(time.time() * 1000)
        window = self.scaling_sample_windows.setdefault(service_id, [])
        cutoff_ms = now_ms - SCALING_WINDOW_MS
        prev_len = len(window)
        window[:] = [sample for sample in window if sample["timestampMs"] >= cutoff_ms]
        had_pruned_samples = len(window) < prev_len

        safe_replicas = max(1, int(pod_replica_count)) if pod_replica_count > 0 else 1
        safe_events = max(0, int(hpa_trigger_events))

        window.append({
            "timestampMs": now_ms,
            "replicaCount": safe_replicas,
            "hpaTriggerEvents": safe_events,
            "observedRps": max(0.0, float(observed_rps)),
        })

        if service_id not in self.replica_baselines:
            self.replica_baselines[service_id] = safe_replicas
        elif safe_replicas < self.replica_baselines[service_id] and observed_rps <= self.throughput_baselines.get(service_id, observed_rps):
            self.replica_baselines[service_id] = safe_replicas

        replica_history = [int(sample["replicaCount"]) for sample in window]
        event_deltas = sum(
            max(0, int(window[i]["hpaTriggerEvents"]) - int(window[i - 1]["hpaTriggerEvents"]))
            for i in range(1, len(window))
        )
        if had_pruned_samples:
            hpa_events_in_window = event_deltas
        else:
            hpa_events_in_window = max(safe_events, event_deltas)

        return {
            "replicaHistory": replica_history,
            "hpaEventsInWindow": hpa_events_in_window,
            "baselineReplicas": self.replica_baselines.get(service_id, 1),
        }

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
        healthy_low_demand: bool = False,
    ) -> Dict[str, Any]:
        safe_rps = max(0.0, float(observed_rps))
        safe_err = min(1.0, max(0.0, float(error_rate)))
        successful_rps = safe_rps * (1.0 - safe_err)
        effective_baseline = max(0.0, float(baseline_rps))

        if safe_rps <= 0.0 and effective_baseline <= 0.0:
            penalty = min(1.0, safe_err) if safe_err > 0.0 else 0.0
            retention_ratio = 1.0 - penalty
        elif effective_baseline <= 0.0 or healthy_low_demand:
            # When incoming demand is simply lower during a healthy/quiet period
            # (no saturation, drift, anomaly, or error surge), do not penalize as a capacity drop.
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
            "healthyLowDemandAdjusted": bool(healthy_low_demand),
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

    # Validates 3-component Scalability (S-Score) weighting matrix via Saaty's AHP (n = 3, RI = 0.58),
    # verifying Consistency Ratio (CR < 0.10) across Scaling Responsiveness (7%), Resource Elasticity (6%),
    # and Scaling Stability (7%) of the 20% Scalability rubric.
    @staticmethod
    def compute_scalability_ahp_validation(
        w_responsiveness: float = 7.0 / 20.0,
        w_elasticity: float = 6.0 / 20.0,
        w_stability: float = 7.0 / 20.0,
        a12: Optional[float] = None,
        a13: Optional[float] = None,
        a23: Optional[float] = None,
    ) -> Dict[str, Any]:
        raw_w = np.array(
            [w_responsiveness, w_elasticity, w_stability], dtype=float
        )
        raw_w = np.maximum(0.0, raw_w)
        total = max(1e-6, float(np.sum(raw_w)))
        target_w = raw_w / total

        explicit_pairs = {
            (0, 1): a12,
            (0, 2): a13,
            (1, 2): a23,
        }
        has_explicit = any(val is not None for val in explicit_pairs.values())

        n = 3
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
        ri_3 = 0.58  # Saaty Random Index for n=3
        cr = ci / ri_3

        rounded = [round(float(val), 4) for val in w]
        resp_w, elas_w, stab_w = rounded
        diff = round(1.0 - sum(rounded), 4)
        resp_w = round(resp_w + diff, 4)

        norm_weights = {
            "scalingResponsiveness": resp_w,
            "resourceElasticity": elas_w,
            "scalingStability": stab_w,
        }
        criteria_labels = [
            "Scaling Responsiveness (S1 · 7%)",
            "Resource Elasticity (S2 · 6%)",
            "Scaling Stability (S3 · 7%)",
        ]

        return {
            "criteria": criteria_labels,
            "labels": criteria_labels,
            "normalizedWeights": norm_weights,
            "weights": norm_weights,
            "rubricPercentOfOverall": {
                k: round(v * 20.0, 2) for k, v in norm_weights.items()
            },
            "pairwiseJudgments": judgments_out,
            "pairwiseMatrix": matrix.tolist(),
            "lambdaMax": round(lambda_max, 4),
            "consistencyIndexCI": round(ci, 4),
            "consistencyIndex": round(ci, 4),
            "randomIndexRI": ri_3,
            "randomIndex": ri_3,
            "consistencyRatioCR": round(cr, 4),
            "consistencyRatio": round(cr, 4),
            "isConsistent": bool(cr < 0.10),
            "threshold": 0.10,
        }

    # Scalability Sub-Component 1: Scaling Responsiveness (7.0 / 20.0 = 35% of S-Score)
    # Evaluates HPA reaction speed / pod spin-up lag under load increases, plus detection of
    # stalled scale-up reactions when a single replica is saturated without HPA scaling.
    @staticmethod
    def compute_scaling_responsiveness(
        pod_spin_up_lag_sec: float = 0.0,
        cpu_millicores: float = 0.0,
        memory_mb: float = 0.0,
        pod_replica_count: int = 1,
        hpa_trigger_events: int = 0,
        cpu_limit_millicores: float = 1000.0,
        memory_limit_mb: float = 512.0,
        target_spin_up_lag_sec: float = 15.0,
        max_acceptable_lag_sec: float = 90.0,
    ) -> Dict[str, Any]:
        safe_lag = max(0.0, float(pod_spin_up_lag_sec))
        safe_replicas = max(1, int(pod_replica_count)) if pod_replica_count > 0 else 1
        safe_events = max(0, int(hpa_trigger_events))

        if safe_lag <= target_spin_up_lag_sec:
            lag_penalty = 0.0
        else:
            span = max(1.0, float(max_acceptable_lag_sec) - float(target_spin_up_lag_sec))
            lag_penalty = min(1.0, (safe_lag - float(target_spin_up_lag_sec)) / span)

        cpu_util = min(1.0, max(0.0, float(cpu_millicores)) / max(1.0, float(cpu_limit_millicores)))
        mem_util = min(1.0, max(0.0, float(memory_mb)) / max(1.0, float(memory_limit_mb)))

        # Detect stalled HPA scale-up: saturated single replica with zero HPA trigger reaction
        if (cpu_util >= 0.75 or mem_util >= 0.80) and safe_replicas <= 1 and safe_events == 0:
            reaction_stall_penalty = min(
                1.0,
                max(0.0, max(cpu_util - 0.65, mem_util - 0.70) / 0.35),
            )
        else:
            reaction_stall_penalty = 0.0

        penalty = round(min(1.0, max(0.0, max(lag_penalty, reaction_stall_penalty))), 3)
        if penalty >= 0.70:
            level = "CRITICAL_LAG"
        elif penalty >= 0.40:
            level = "SLOW_SCALING"
        elif penalty >= 0.15:
            level = "MODERATE_LAG"
        else:
            level = "RESPONSIVE"

        return {
            "responsivenessScore": penalty,
            "responsivenessLevel": level,
            "podSpinUpLagSec": round(safe_lag, 2),
            "targetSpinUpLagSec": float(target_spin_up_lag_sec),
            "lagPenalty": round(lag_penalty, 3),
            "reactionStallPenalty": round(reaction_stall_penalty, 3),
        }

    # Scalability Sub-Component 2: Resource Elasticity (6.0 / 20.0 = 30% of S-Score)
    # Evaluates how proportionally replica counts and resource capacity scale up/down with traffic
    # (penalizing both under-provisioning during load surges and stranded over-provisioning at low load).
    @staticmethod
    def compute_resource_elasticity(
        observed_rps: float = 0.0,
        baseline_rps: float = 0.0,
        pod_replica_count: int = 1,
        baseline_replicas: int = 1,
        cpu_millicores: float = 0.0,
        memory_mb: float = 0.0,
        cpu_limit_millicores: float = 1000.0,
        memory_limit_mb: float = 512.0,
    ) -> Dict[str, Any]:
        safe_rps = max(0.0, float(observed_rps))
        safe_base_rps = max(0.0, float(baseline_rps))
        actual_replicas = max(1, int(pod_replica_count)) if pod_replica_count > 0 else 1
        base_replicas = max(1, int(baseline_replicas)) if baseline_replicas > 0 else 1

        if safe_base_rps > 0.0 and safe_rps > 0.0:
            rps_per_replica = safe_base_rps / base_replicas
            expected_replicas = max(1.0, safe_rps / max(1e-6, rps_per_replica))
            if actual_replicas < expected_replicas:
                # Under-provisioned during traffic growth
                proportionality_gap = min(
                    1.0, (expected_replicas - actual_replicas) / expected_replicas
                )
            elif actual_replicas > expected_replicas:
                # Over-provisioned / slow scale-in after traffic drops
                proportionality_gap = min(
                    1.0, 0.75 * (actual_replicas - expected_replicas) / actual_replicas
                )
            else:
                proportionality_gap = 0.0
            elasticity_ratio = round(actual_replicas / expected_replicas, 3)
        elif safe_rps <= 0.0 and actual_replicas > base_replicas:
            expected_replicas = float(base_replicas)
            proportionality_gap = min(
                1.0, 0.75 * (actual_replicas - base_replicas) / actual_replicas
            )
            elasticity_ratio = round(actual_replicas / expected_replicas, 3)
        else:
            expected_replicas = float(actual_replicas)
            proportionality_gap = 0.0
            elasticity_ratio = 1.0

        cpu_util = min(1.0, max(0.0, float(cpu_millicores)) / max(1.0, float(cpu_limit_millicores)))
        mem_util = min(1.0, max(0.0, float(memory_mb)) / max(1.0, float(memory_limit_mb)))
        peak_util = max(cpu_util, mem_util)

        # Ideal elastic operating headroom band: <= 70% utilization; avoid idle multi-replica waste (< 15%)
        saturation_gap = (
            min(1.0, (peak_util - 0.70) / 0.30) if peak_util > 0.70 else 0.0
        )
        waste_gap = (
            min(1.0, (0.15 - peak_util) / 0.15) * 0.5
            if (actual_replicas > 1 and peak_util < 0.15)
            else 0.0
        )
        headroom_penalty = max(saturation_gap, waste_gap)

        if safe_base_rps > 0.0 and safe_rps > 0.0:
            penalty = min(1.0, max(0.0, 0.65 * proportionality_gap + 0.35 * headroom_penalty))
        else:
            penalty = min(1.0, max(0.0, max(proportionality_gap, headroom_penalty)))

        penalty = round(penalty, 3)
        if penalty >= 0.70:
            level = "RIGID"
        elif penalty >= 0.40:
            level = "UNDER_ELASTIC"
        elif penalty >= 0.15:
            level = "MODERATE_ELASTICITY"
        else:
            level = "ELASTIC"

        return {
            "elasticityScore": penalty,
            "elasticityLevel": level,
            "podReplicaCount": actual_replicas,
            "baselineReplicas": base_replicas,
            "expectedReplicas": round(expected_replicas, 2),
            "elasticityRatio": elasticity_ratio,
            "proportionalityGap": round(proportionality_gap, 3),
            "headroomPenalty": round(headroom_penalty, 3),
        }

    # Scalability Sub-Component 3: Scaling Stability (7.0 / 20.0 = 35% of S-Score)
    # Evaluates whether scaling occurs smoothly without pod thrashing/flapping (rapid up/down reversals)
    # or excessive HPA trigger churn within the evaluation window.
    @staticmethod
    def compute_scaling_stability(
        hpa_trigger_events: int = 0,
        replica_history: Optional[List[int]] = None,
        oscillation_threshold: int = 3,
        event_churn_threshold: int = 6,
    ) -> Dict[str, Any]:
        safe_events = max(0, int(hpa_trigger_events))
        history = [int(r) for r in (replica_history or []) if r is not None]

        deltas = [
            history[i] - history[i - 1]
            for i in range(1, len(history))
            if history[i] != history[i - 1]
        ]
        oscillation_count = sum(
            1
            for i in range(1, len(deltas))
            if (deltas[i] > 0) != (deltas[i - 1] > 0)
        )
        flapping_penalty = min(
            1.0, oscillation_count / max(1, int(oscillation_threshold))
        )

        # Up to 2 HPA triggers (e.g., 1 scale-up + 1 scale-down) is healthy; higher frequency indicates churn
        if safe_events <= 2:
            churn_penalty = 0.0
        else:
            churn_span = max(1.0, float(event_churn_threshold) - 2.0)
            churn_penalty = min(1.0, (safe_events - 2.0) / churn_span)

        if len(deltas) >= 2:
            penalty = min(
                1.0,
                max(flapping_penalty, 0.65 * flapping_penalty + 0.35 * churn_penalty),
            )
        else:
            penalty = max(flapping_penalty, churn_penalty)

        penalty = round(min(1.0, max(0.0, penalty)), 3)
        if penalty >= 0.70:
            level = "THRASHING"
        elif penalty >= 0.40:
            level = "UNSTABLE"
        elif penalty >= 0.15:
            level = "MINOR_FLAPPING"
        else:
            level = "STABLE"

        return {
            "stabilityScore": penalty,
            "stabilityLevel": level,
            "hpaTriggerEvents": safe_events,
            "replicaTransitions": len(deltas),
            "oscillationCount": oscillation_count,
            "flappingPenalty": round(flapping_penalty, 3),
            "churnPenalty": round(churn_penalty, 3),
        }

    # Composite S-Score Calculator (20% of overall OP Assessment Rubric):
    # Combines Scaling Responsiveness (7/20 = 35%), Resource Elasticity (6/20 = 30%),
    # and Scaling Stability (7/20 = 35%) into a 0-100 Scalability Score:
    #   S-Score = 100 * (1 - [w_resp * Responsiveness + w_elas * Elasticity + w_stab * Stability])
    @staticmethod
    def compute_scalability_score(
        pod_spin_up_lag_sec: float = 0.0,
        observed_rps: float = 0.0,
        baseline_rps: float = 0.0,
        pod_replica_count: int = 1,
        baseline_replicas: int = 1,
        hpa_trigger_events: int = 0,
        replica_history: Optional[List[int]] = None,
        cpu_millicores: float = 0.0,
        memory_mb: float = 0.0,
        cpu_limit_millicores: float = 1000.0,
        memory_limit_mb: float = 512.0,
        custom_weights: Optional[Dict[str, float]] = None,
        gate_threshold: float = CRITICAL_GATE_THRESHOLD,
        gate_cap: float = CRITICAL_GATE_CAP,
    ) -> Dict[str, Any]:
        total_rubric = sum(SCALABILITY_RUBRIC_WEIGHTS.values())
        w_resp = float(
            (custom_weights or {}).get(
                "scalingResponsiveness",
                SCALABILITY_RUBRIC_WEIGHTS["scalingResponsiveness"] / total_rubric,
            )
        )
        w_elas = float(
            (custom_weights or {}).get(
                "resourceElasticity",
                SCALABILITY_RUBRIC_WEIGHTS["resourceElasticity"] / total_rubric,
            )
        )
        w_stab = float(
            (custom_weights or {}).get(
                "scalingStability",
                SCALABILITY_RUBRIC_WEIGHTS["scalingStability"] / total_rubric,
            )
        )
        w_sum = max(1e-6, max(0.0, w_resp) + max(0.0, w_elas) + max(0.0, w_stab))
        norm_weights = {
            "scalingResponsiveness": round(max(0.0, w_resp) / w_sum, 4),
            "resourceElasticity": round(max(0.0, w_elas) / w_sum, 4),
            "scalingStability": round(max(0.0, w_stab) / w_sum, 4),
        }
        # Ensure normalized weights sum cleanly to 1.0000
        diff = round(1.0 - sum(norm_weights.values()), 4)
        norm_weights["scalingResponsiveness"] = round(
            norm_weights["scalingResponsiveness"] + diff, 4
        )

        resp_info = PScoreAndRecommendationEngine.compute_scaling_responsiveness(
            pod_spin_up_lag_sec=pod_spin_up_lag_sec,
            cpu_millicores=cpu_millicores,
            memory_mb=memory_mb,
            pod_replica_count=pod_replica_count,
            hpa_trigger_events=hpa_trigger_events,
            cpu_limit_millicores=cpu_limit_millicores,
            memory_limit_mb=memory_limit_mb,
        )
        elas_info = PScoreAndRecommendationEngine.compute_resource_elasticity(
            observed_rps=observed_rps,
            baseline_rps=baseline_rps,
            pod_replica_count=pod_replica_count,
            baseline_replicas=baseline_replicas,
            cpu_millicores=cpu_millicores,
            memory_mb=memory_mb,
            cpu_limit_millicores=cpu_limit_millicores,
            memory_limit_mb=memory_limit_mb,
        )
        stab_info = PScoreAndRecommendationEngine.compute_scaling_stability(
            hpa_trigger_events=hpa_trigger_events,
            replica_history=replica_history,
        )

        resp_penalty = float(resp_info["responsivenessScore"])
        elas_penalty = float(elas_info["elasticityScore"])
        stab_penalty = float(stab_info["stabilityScore"])

        resp_weighted = resp_penalty * norm_weights["scalingResponsiveness"]
        elas_weighted = elas_penalty * norm_weights["resourceElasticity"]
        stab_weighted = stab_penalty * norm_weights["scalingStability"]
        total_penalty = resp_weighted + elas_weighted + stab_weighted

        raw_s_score = max(0.0, min(100.0, 100.0 * (1.0 - total_penalty)))
        gate_applied = max(resp_penalty, elas_penalty, stab_penalty) >= float(gate_threshold)
        gated_s_score = min(raw_s_score, float(gate_cap)) if gate_applied else raw_s_score
        s_score = round(gated_s_score, 1)
        tier_info = PScoreAndRecommendationEngine.map_score_to_tier(s_score)

        return {
            "sScore": s_score,
            "gateApplied": gate_applied,
            "gateThreshold": float(gate_threshold),
            "gateCap": float(gate_cap),
            "maturityTier": tier_info,
            "weights": norm_weights,
            "rubricPercentOfOverall": {
                k: round(v * total_rubric, 2) for k, v in norm_weights.items()
            },
            "signals": {
                "scalingResponsivenessScore": resp_penalty,
                "scalingResponsivenessLevel": resp_info["responsivenessLevel"],
                "podSpinUpLagSec": resp_info["podSpinUpLagSec"],
                "lagPenalty": resp_info["lagPenalty"],
                "reactionStallPenalty": resp_info["reactionStallPenalty"],
                "resourceElasticityScore": elas_penalty,
                "resourceElasticityLevel": elas_info["elasticityLevel"],
                "podReplicaCount": elas_info["podReplicaCount"],
                "baselineReplicas": elas_info["baselineReplicas"],
                "expectedReplicas": elas_info["expectedReplicas"],
                "elasticityRatio": elas_info["elasticityRatio"],
                "proportionalityGap": elas_info["proportionalityGap"],
                "headroomPenalty": elas_info["headroomPenalty"],
                "scalingStabilityScore": stab_penalty,
                "scalingStabilityLevel": stab_info["stabilityLevel"],
                "hpaTriggerEvents": stab_info["hpaTriggerEvents"],
                "replicaTransitions": stab_info["replicaTransitions"],
                "oscillationCount": stab_info["oscillationCount"],
                "flappingPenalty": stab_info["flappingPenalty"],
                "churnPenalty": stab_info["churnPenalty"],
            },
            "subComponents": {
                "scalingResponsiveness": resp_info,
                "resourceElasticity": elas_info,
                "scalingStability": stab_info,
            },
            "penalties": {
                "scalingResponsivenessPenaltyPts": round(resp_weighted * 100.0, 2),
                "resourceElasticityPenaltyPts": round(elas_weighted * 100.0, 2),
                "scalingStabilityPenaltyPts": round(stab_weighted * 100.0, 2),
                "totalPenaltyPts": round(total_penalty * 100.0, 2),
            },
        }

    # Combines P-Score (15% Performance rubric) and S-Score (20% Scalability rubric) into the
    # 35% Operational Performance (OP) Assessment Dimension rollup.
    @staticmethod
    def compute_operational_performance_rollup(
        p_score: float, s_score: float
    ) -> Dict[str, Any]:
        safe_p = max(0.0, min(100.0, float(p_score)))
        safe_s = max(0.0, min(100.0, float(s_score)))
        perf_max = float(sum(PERF_RUBRIC_WEIGHTS.values()))
        scale_max = float(sum(SCALABILITY_RUBRIC_WEIGHTS.values()))
        max_op_pts = perf_max + scale_max

        performance_pts = round((safe_p / 100.0) * perf_max, 2)
        scalability_pts = round((safe_s / 100.0) * scale_max, 2)
        total_op_pts = round(performance_pts + scalability_pts, 2)
        overall_op_score = round((total_op_pts / max(1e-6, max_op_pts)) * 100.0, 1)

        return {
            "overallOpScore": overall_op_score,
            "performancePts": performance_pts,
            "performanceMaxPts": perf_max,
            "scalabilityPts": scalability_pts,
            "scalabilityMaxPts": scale_max,
            "totalOpPts": total_op_pts,
            "maxOpPts": max_op_pts,
            "maturityTier": PScoreAndRecommendationEngine.map_score_to_tier(overall_op_score),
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
        scalability_info: Optional[Dict[str, Any]] = None,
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

        # Scalability Recommendations (S-Score: Responsiveness 35%, Elasticity 30%, Stability 35%)
        scale_signals = (scalability_info or {}).get("signals") or {}
        scale_weights = (scalability_info or {}).get("weights") or self.default_scalability_weights

        # Rule 6: HPA Scaling Responsiveness & Pod Spin-Up Lag
        resp_score = float(scale_signals.get("scalingResponsivenessScore") or 0.0)
        spinup_lag = float(scale_signals.get("podSpinUpLagSec") or 0.0)
        if resp_score >= 0.30:
            s_gain = round(
                resp_score * 0.65 * float(scale_weights.get("scalingResponsiveness", 0.35)) * 100.0,
                2,
            )
            s_gain = max(1.5, s_gain)
            cluster_gain = round(s_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-SCALE-RESP-06",
                    "ruleId": "REC-SCALE-RESP-06",
                    "serviceId": service_id,
                    "category": "SCALING_RESPONSIVENESS",
                    "title": f"Reduce Pod Spin-Up Lag & Tune HPA Scale-Up Policy on {service_id}",
                    "impact": "HIGH" if resp_score >= 0.60 else "MEDIUM",
                    "effort": "MEDIUM",
                    "description": (
                        f"Scaling responsiveness penalty is {resp_score:.3f} (Pod Spin-Up Lag={spinup_lag:.1f}s). "
                        "Using slim container images, fast startup/readiness probes, and aggressive HPA scaleUp policies reduces reaction lag during traffic bursts."
                    ),
                    "expectedPScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "expectedSScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "projectedServiceDeltaPts": s_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"Spin-Up Lag: {spinup_lag:.1f}s | Level: {scale_signals.get('scalingResponsivenessLevel', 'SLOW_SCALING')} | ResponsivenessPenalty: {resp_score:.3f}"
                    ),
                }
            )

        # Rule 7: Resource Elasticity & Replica-to-Traffic Alignment
        elas_score = float(scale_signals.get("resourceElasticityScore") or 0.0)
        actual_rep = int(scale_signals.get("podReplicaCount") or 1)
        expected_rep = float(scale_signals.get("expectedReplicas") or 1.0)
        if elas_score >= 0.30:
            s_gain = round(
                elas_score * 0.60 * float(scale_weights.get("resourceElasticity", 0.30)) * 100.0,
                2,
            )
            s_gain = max(1.5, s_gain)
            cluster_gain = round(s_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-SCALE-ELAS-07",
                    "ruleId": "REC-SCALE-ELAS-07",
                    "serviceId": service_id,
                    "category": "RESOURCE_ELASTICITY",
                    "title": f"Align HPA Traffic Metrics & Replica Bounds for {service_id}",
                    "impact": "HIGH" if elas_score >= 0.60 else "MEDIUM",
                    "effort": "MEDIUM",
                    "description": (
                        f"Resource elasticity penalty is {elas_score:.3f} (Active Replicas={actual_rep} vs Expected={expected_rep:.1f}). "
                        "Enabling RPS/QPS-based custom metrics scaling (KEDA / Prometheus Adapter) and right-sizing min/max replicas keeps capacity proportional to traffic."
                    ),
                    "expectedPScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "expectedSScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "projectedServiceDeltaPts": s_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"Replicas: {actual_rep} vs Expected: {expected_rep:.1f} | Ratio: {scale_signals.get('elasticityRatio', 1.0)} | ElasticityPenalty: {elas_score:.3f}"
                    ),
                }
            )

        # Rule 8: Scaling Stability & Anti-Thrashing Cooldown
        stab_score = float(scale_signals.get("scalingStabilityScore") or 0.0)
        osc_count = int(scale_signals.get("oscillationCount") or 0)
        hpa_events = int(scale_signals.get("hpaTriggerEvents") or 0)
        if stab_score >= 0.30:
            s_gain = round(
                stab_score * 0.70 * float(scale_weights.get("scalingStability", 0.35)) * 100.0,
                2,
            )
            s_gain = max(1.5, s_gain)
            cluster_gain = round(s_gain / n_svcs, 2)
            recommendations.append(
                {
                    "id": f"{service_id}-REC-SCALE-STAB-08",
                    "ruleId": "REC-SCALE-STAB-08",
                    "serviceId": service_id,
                    "category": "SCALING_STABILITY",
                    "title": f"Add HPA Scale-Down Stabilization Window to Stop Thrashing on {service_id}",
                    "impact": "HIGH" if stab_score >= 0.60 else "MEDIUM",
                    "effort": "LOW",
                    "description": (
                        f"Scaling stability penalty is {stab_score:.3f} ({osc_count} direction reversals, {hpa_events} HPA triggers). "
                        "Configuring behavior.scaleDown.stabilizationWindowSeconds (e.g., 300s) and percentage rate limits prevents pod flapping."
                    ),
                    "expectedPScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "expectedSScoreImprovement": f"+{s_gain:.1f} S-Score pts on {service_id}",
                    "projectedServiceDeltaPts": s_gain,
                    "projectedClusterDeltaPts": cluster_gain,
                    "triggerEvidence": (
                        f"Oscillations: {osc_count} | HPA Events: {hpa_events} | StabilityPenalty: {stab_score:.3f}"
                    ),
                }
            )

        return recommendations

    # Executes end-to-end cluster operational performance evaluation: aggregates 5-component P-Score,
    # 3-component S-Score, combined 35% OP rollup, AHP validations, and prescriptive remediations.
    def evaluate_cluster_pscore(
        self,
        requested_services: Optional[List[str]] = None,
        latest_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        custom_weights: Optional[Dict[str, float]] = None,
        pairwise_judgments: Optional[Dict[str, Optional[float]]] = None,
        scalability_weights: Optional[Dict[str, float]] = None,
        scalability_pairwise_judgments: Optional[Dict[str, Optional[float]]] = None,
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

        sw_resp = float(
            (scalability_weights or {}).get(
                "scalingResponsiveness",
                self.default_scalability_weights["scalingResponsiveness"],
            )
        )
        sw_elas = float(
            (scalability_weights or {}).get(
                "resourceElasticity",
                self.default_scalability_weights["resourceElasticity"],
            )
        )
        sw_stab = float(
            (scalability_weights or {}).get(
                "scalingStability",
                self.default_scalability_weights["scalingStability"],
            )
        )
        spw = scalability_pairwise_judgments or {}
        scalability_ahp_info = self.compute_scalability_ahp_validation(
            sw_resp,
            sw_elas,
            sw_stab,
            a12=spw.get("a12"),
            a13=spw.get("a13"),
            a23=spw.get("a23"),
        )
        norm_scale_weights = scalability_ahp_info["normalizedWeights"]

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
            empty_op = self.compute_operational_performance_rollup(0.0, 0.0)
            return {
                "engine": "Python FastAPI Composite P-Score, S-Score & Recommendation Engine",
                "evaluatedAt": int(time.time() * 1000),
                "overallPScore": 0.0,
                "overallSScore": 0.0,
                "overallOpScore": 0.0,
                "maturityScore": 0.0,
                "maturityTier": self.map_score_to_tier(0.0),
                "scalabilityMaturityTier": self.map_score_to_tier(0.0),
                "opRubricRollup": empty_op,
                "weights": weights,
                "scalabilityWeights": norm_scale_weights,
                "ahpValidation": ahp_info,
                "scalabilityAhpValidation": scalability_ahp_info,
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
            jaeger_traces = snap.get("jaeger") or []

            drift_info = drift_map.get(svc_id) or {}
            fanout_info = fanout_map.get(svc_id) or {}

            raw_k8s_uptime = k8s.get("uptimeSeconds")
            k8s_source_ok = bool((snap.get("sources") or {}).get("kubernetes"))

            override = (latest_overrides or {}).get(svc_id)
            has_feature_override = bool(
                override
                and isinstance(override.get("feature_vector"), list)
                and len(override["feature_vector"]) == 4
            )
            override_k8s = (override or {}).get("scalability") if isinstance(override, dict) else None
            has_scalability_override = isinstance(override_k8s, dict) and bool(override_k8s)

            has_prom_signal = any(
                float(prom.get(k) or 0.0) > 0.0
                for k in (
                    "cpuUsageMillicores",
                    "memoryUsageMB",
                    "diskIoBytesPerSec",
                    "avgResponseTimeMs",
                    "p95LatencyMs",
                    "p99LatencyMs",
                    "rps",
                )
            )
            has_loki_signal = int(loki.get("totalCount") or 0) > 0 or int(loki.get("errorCount") or 0) > 0
            has_jaeger_signal = isinstance(jaeger_traces, list) and len(jaeger_traces) > 0
            has_k8s_signal = (
                int(k8s.get("podReplicaCount") or 0) > 0
                or float(k8s.get("uptimeSeconds") or 0.0) > 0.0
            )
            has_telemetry = bool(
                drift_info.get("hasTelemetry")
                or fanout_info.get("hasTelemetry")
                or has_prom_signal
                or has_loki_signal
                or has_jaeger_signal
                or has_k8s_signal
                or has_feature_override
                or has_scalability_override
            )

            if not has_telemetry:
                empty_tier = self.map_score_to_tier(0.0)
                empty_op = self.compute_operational_performance_rollup(0.0, 0.0)
                empty_apdex = self.compute_apdex_and_tail(0.0, 0.0, 0.0, 0)
                empty_scalability = self.compute_scalability_score(
                    pod_spin_up_lag_sec=0.0,
                    observed_rps=0.0,
                    baseline_rps=0.0,
                    pod_replica_count=0,
                    baseline_replicas=1,
                    hpa_trigger_events=0,
                    replica_history=[],
                    cpu_millicores=0.0,
                    memory_mb=0.0,
                    custom_weights=norm_scale_weights,
                )
                empty_scalability["sScore"] = 0.0
                empty_scalability["gateApplied"] = False
                empty_scalability["maturityTier"] = empty_tier
                service_evaluations.append(
                    {
                        "serviceId": svc_id,
                        "hasTelemetry": False,
                        "pScore": 0.0,
                        "sScore": 0.0,
                        "opScore": 0.0,
                        "gateApplied": False,
                        "scalabilityGateApplied": False,
                        "maturityTier": empty_tier,
                        "scalabilityTier": empty_tier,
                        "opRubricRollup": empty_op,
                        "apdexAndTail": empty_apdex,
                        "scalability": empty_scalability,
                        "signals": {
                            "driftScore": 0.0,
                            "driftLevel": drift_info.get("driftLevel", "NO_DATA"),
                            "liveP95LatencyMs": 0.0,
                            "historicalBaselineMs": 0.0,
                            "fanOutScore": 0.0,
                            "fanOutLevel": fanout_info.get("fanOutLevel", "NO_DATA"),
                            "directFanOutCount": 0,
                            "maxDependencyDepth": 0,
                            "executionPattern": "SINGLE",
                            "sequentialRatio": 0.0,
                            "isApiGateway": False,
                            "attenuationFactor": 1.0,
                            "throughputScore": 0.0,
                            "throughputLevel": "NO_DATA",
                            "observedRps": 0.0,
                            "successfulRps": 0.0,
                            "baselineRps": 0.0,
                            "capacityRetentionPct": 0.0,
                            "resourceScore": 0.0,
                            "resourceLevel": "NO_DATA",
                            "cpuUtilizationPct": 0.0,
                            "memoryUtilizationPct": 0.0,
                            "cpuPerRequestMillicores": 0.0,
                            "memoryPerRequestMB": 0.0,
                            "anomalyScore": 0.0,
                            "isAnomaly": False,
                            "prefiltered": False,
                            "featureAttributions": None,
                            "scalingResponsivenessScore": 0.0,
                            "scalingResponsivenessLevel": "NO_DATA",
                            "resourceElasticityScore": 0.0,
                            "resourceElasticityLevel": "NO_DATA",
                            "scalingStabilityScore": 0.0,
                            "scalingStabilityLevel": "NO_DATA",
                        },
                        "penalties": {
                            "driftPenaltyPts": 0.0,
                            "fanOutPenaltyPts": 0.0,
                            "throughputPenaltyPts": 0.0,
                            "resourcePenaltyPts": 0.0,
                            "anomalyPenaltyPts": 0.0,
                            "totalPenaltyPts": 0.0,
                        },
                        "rawMetrics": {
                            "cpuUsageMillicores": 0.0,
                            "memoryUsageMB": 0.0,
                            "avgResponseTimeMs": 0.0,
                            "p95LatencyMs": 0.0,
                            "p99LatencyMs": 0.0,
                            "rps": 0.0,
                            "uptimeSeconds": 0.0,
                            "podReplicaCount": 0,
                            "hpaTriggerEvents": 0,
                            "podSpinUpLagSec": 0.0,
                        },
                    }
                )
                continue

            # Centralized per-service relative normalization (Single Source of Truth):
            # CPU_usage/CPU_limit, RAM_usage/RAM_limit, P95_latency/Latency_SLO, FailedRequests/TotalRequests
            norm_res = self.normalizer.normalize_snapshot(
                service_id=svc_id,
                snapshot=snap,
                decimals=4,
            )
            svc_profile = norm_res.profile
            svc_diagnostics = norm_res.diagnostics

            if has_feature_override:
                vec = override["feature_vector"]
                ov_uptime = override.get("pod_uptime_sec")
                if ov_uptime is not None:
                    uptime_sec = float(ov_uptime)
                elif raw_k8s_uptime is not None and (k8s_source_ok or float(raw_k8s_uptime) > 0):
                    uptime_sec = float(raw_k8s_uptime)
                else:
                    uptime_sec = 120.0
                rolling_vec = self._rolling_anomaly_vector(svc_id, vec, uptime_sec)
                anom_res = self.detector.predict(
                    rolling_vec,
                    uptime_sec,
                    feature_names=self.normalizer.feature_order,
                    schema_version=self.normalizer.schema_version,
                )
            else:
                if raw_k8s_uptime is not None and (k8s_source_ok or float(raw_k8s_uptime) > 0):
                    uptime_sec = float(raw_k8s_uptime)
                else:
                    uptime_sec = 120.0
                vec = norm_res.feature_vector
                if not norm_res.telemetry_complete:
                    # Do NOT feed missing/zero-masked telemetry into rolling window or ML model
                    anom_res = self.detector.predict(
                        vec,
                        uptime_sec,
                        record_for_training=False,
                        feature_names=self.normalizer.feature_order,
                        schema_version=self.normalizer.schema_version,
                        missing_features=norm_res.missing_features,
                    )
                else:
                    rolling_vec = self._rolling_anomaly_vector(svc_id, vec, uptime_sec)
                    live_p95_for_causal = float(
                        prom.get("p95LatencyMs") or prom.get("avgResponseTimeMs") or 0.0
                    )
                    live_p50_for_causal = float(
                        prom.get("avgResponseTimeMs") or live_p95_for_causal
                    )
                    causal_vec = self.causal_calibrator.observe(
                        svc_id,
                        cpu_norm=vec[0],
                        mem_norm=vec[1],
                        p95_ms=live_p95_for_causal,
                        p50_ms=live_p50_for_causal,
                        uptime_sec=uptime_sec,
                    )
                    anom_res = self.detector.predict(
                        rolling_vec,
                        uptime_sec,
                        feature_names=self.normalizer.feature_order,
                        schema_version=self.normalizer.schema_version,
                        causal_feature_vector=causal_vec if self.detector.has_causal_rolling_model else None,
                    )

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

            # Resource readings scaled against per-service CPU & Memory limits
            cpu_m_val = float(prom.get("cpuUsageMillicores") or 0.0)
            mem_mb_val = float(prom.get("memoryUsageMB") or 0.0)
            if has_feature_override:
                cpu_m_val = max(
                    cpu_m_val,
                    float(override["feature_vector"][0]) * svc_profile.cpu_limit_millicores,
                )
                mem_mb_val = max(
                    mem_mb_val,
                    float(override["feature_vector"][1]) * svc_profile.memory_limit_mb,
                )
            peak_util = max(
                min(1.0, max(0.0, cpu_m_val) / max(1.0, svc_profile.cpu_limit_millicores)),
                min(1.0, max(0.0, mem_mb_val) / max(1.0, svc_profile.memory_limit_mb)),
            )

            # Sub-Component 3: Throughput Efficiency (3% / 15% -> 20% of P-Score)
            # Uses request-based ErrorRate = FailedRequests / TotalRequests (strictly separated from OOM/packet drops)
            obs_rps = float(prom.get("rps") or 0.0)
            if override and isinstance(override.get("prediction"), dict):
                obs_rps = max(obs_rps, float(override["prediction"].get("live_rps") or 0.0))
            live_err_rate = norm_res.error_rate
            if has_feature_override:
                live_err_rate = max(live_err_rate, float(override["feature_vector"][3]))

            prev_base_rps = self.throughput_baselines.get(svc_id, 0.0)
            is_healthy_steady = (
                live_err_rate < 0.05
                and peak_util <= 0.65
                and drift_score < 0.20
                and not bool(anom_res.get("is_anomaly"))
            )
            if obs_rps > 0.0:
                if prev_base_rps <= 0.0:
                    # Normalize initial baseline if first observation occurs during saturation
                    self.throughput_baselines[svc_id] = (
                        round(obs_rps * (0.50 / peak_util), 2)
                        if peak_util > 0.70
                        else obs_rps
                    )
                elif is_healthy_steady:
                    # Bounded EMA adapts smoothly to steady-state traffic without ratcheting to transient load-test peaks
                    if obs_rps < prev_base_rps * 0.50 and peak_util < 0.40:
                        self.throughput_baselines[svc_id] = round(
                            0.5 * prev_base_rps + 0.5 * obs_rps, 2
                        )
                    else:
                        capped_obs = min(obs_rps, prev_base_rps * 1.25)
                        self.throughput_baselines[svc_id] = round(
                            0.8 * prev_base_rps + 0.2 * capped_obs, 2
                        )

            baseline_rps = self.throughput_baselines.get(svc_id, obs_rps)
            is_healthy_low_demand = (
                obs_rps < baseline_rps
                and live_err_rate < 0.05
                and peak_util < 0.50
                and drift_score < 0.15
                and not bool(anom_res.get("is_anomaly"))
            )
            throughput_info = self.compute_throughput_efficiency(
                obs_rps,
                baseline_rps,
                live_err_rate,
                healthy_low_demand=is_healthy_low_demand,
            )
            throughput_score = float(throughput_info["throughputScore"])

            # Sub-Component 4: Resource Efficiency (2% / 15% -> 13.3% of P-Score)
            resource_info = self.compute_resource_efficiency(
                cpu_m_val,
                mem_mb_val,
                obs_rps,
                cpu_limit_millicores=svc_profile.cpu_limit_millicores,
                memory_limit_mb=svc_profile.memory_limit_mb,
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

            raw_p_score = max(0.0, min(100.0, 100.0 * (1.0 - total_penalty)))
            p_gate_applied = (
                max(drift_score, fanout_score, throughput_score, resource_score, anomaly_score)
                >= CRITICAL_GATE_THRESHOLD
            )
            p_score = round(
                min(raw_p_score, CRITICAL_GATE_CAP) if p_gate_applied else raw_p_score,
                1,
            )
            tier_info = self.map_score_to_tier(p_score)

            # Scalability Evaluation (S-Score: 20% of overall OP Assessment Rubric)
            raw_replicas = int(k8s.get("podReplicaCount") or 0)
            raw_hpa_events = int(k8s.get("hpaTriggerEvents") or 0)
            raw_spinup_lag = float(k8s.get("podSpinUpLagSec") or 0.0)
            if isinstance(override_k8s, dict):
                if override_k8s.get("podReplicaCount") is not None:
                    raw_replicas = int(override_k8s["podReplicaCount"])
                if override_k8s.get("hpaTriggerEvents") is not None:
                    raw_hpa_events = int(override_k8s["hpaTriggerEvents"])
                if override_k8s.get("podSpinUpLagSec") is not None:
                    raw_spinup_lag = float(override_k8s["podSpinUpLagSec"])

            effective_replicas = raw_replicas if raw_replicas > 0 else 1
            scaling_window = self._record_scaling_sample(
                svc_id, effective_replicas, raw_hpa_events, obs_rps
            )
            if svc_id not in self.scalability_rps_baselines:
                if prev_base_rps > 0.0:
                    self.scalability_rps_baselines[svc_id] = prev_base_rps
                elif obs_rps > 0.0:
                    self.scalability_rps_baselines[svc_id] = (
                        obs_rps * (0.50 / peak_util) if peak_util > 0.70 else obs_rps
                    )
            elif (
                obs_rps > 0.0
                and peak_util <= 0.65
                and live_err_rate < 0.05
                and effective_replicas == scaling_window["baselineReplicas"]
            ):
                self.scalability_rps_baselines[svc_id] = round(
                    0.8 * self.scalability_rps_baselines[svc_id] + 0.2 * obs_rps, 2
                )

            scale_baseline_rps = self.scalability_rps_baselines.get(svc_id, baseline_rps)
            if isinstance(override_k8s, dict) and override_k8s.get("baselineRps") is not None:
                scale_baseline_rps = float(override_k8s["baselineRps"])

            override_history = (
                override_k8s.get("replicaHistory")
                if isinstance(override_k8s, dict) and isinstance(override_k8s.get("replicaHistory"), list)
                else None
            )
            scalability_info = self.compute_scalability_score(
                pod_spin_up_lag_sec=raw_spinup_lag,
                observed_rps=obs_rps,
                baseline_rps=scale_baseline_rps,
                pod_replica_count=effective_replicas,
                baseline_replicas=scaling_window["baselineReplicas"],
                hpa_trigger_events=scaling_window["hpaEventsInWindow"],
                replica_history=override_history or scaling_window["replicaHistory"],
                cpu_millicores=cpu_m_val,
                memory_mb=mem_mb_val,
                cpu_limit_millicores=svc_profile.cpu_limit_millicores,
                memory_limit_mb=svc_profile.memory_limit_mb,
                custom_weights=norm_scale_weights,
            )
            s_score = float(scalability_info["sScore"])
            op_rollup = self.compute_operational_performance_rollup(p_score, s_score)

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
                scalability_info=scalability_info,
            )
            all_recommendations.extend(recs)

            service_evaluations.append(
                {
                    "serviceId": svc_id,
                    "hasTelemetry": has_telemetry,
                    "pScore": p_score,
                    "sScore": s_score,
                    "opScore": op_rollup["overallOpScore"],
                    "gateApplied": p_gate_applied,
                    "scalabilityGateApplied": bool(scalability_info.get("gateApplied")),
                    "maturityTier": tier_info,
                    "scalabilityTier": scalability_info["maturityTier"],
                    "opRubricRollup": op_rollup,
                    "apdexAndTail": apdex_tail,
                    "scalability": scalability_info,
                    "schemaVersion": self.normalizer.schema_version,
                    "telemetryComplete": norm_res.telemetry_complete,
                    "missingFeatures": list(norm_res.missing_features),
                    "mlInferenceStatus": anom_res.get("status", "NORMAL"),
                    "mlInferenceMode": anom_res.get("inference_mode", "canonical_4d"),
                    "normalizationProfile": svc_profile.to_dict(),
                    "diagnostics": svc_diagnostics.to_dict(),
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
                        "scalingResponsivenessScore": scalability_info["signals"]["scalingResponsivenessScore"],
                        "scalingResponsivenessLevel": scalability_info["signals"]["scalingResponsivenessLevel"],
                        "resourceElasticityScore": scalability_info["signals"]["resourceElasticityScore"],
                        "resourceElasticityLevel": scalability_info["signals"]["resourceElasticityLevel"],
                        "scalingStabilityScore": scalability_info["signals"]["scalingStabilityScore"],
                        "scalingStabilityLevel": scalability_info["signals"]["scalingStabilityLevel"],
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
                        "podReplicaCount": effective_replicas,
                        "hpaTriggerEvents": scaling_window["hpaEventsInWindow"],
                        "podSpinUpLagSec": round(raw_spinup_lag, 2),
                    },
                }
            )

        active_evals = [e for e in service_evaluations if e["hasTelemetry"]]
        if active_evals:
            overall_p_score = round(
                sum(e["pScore"] for e in active_evals) / len(active_evals), 1
            )
            overall_s_score = round(
                sum(e["sScore"] for e in active_evals) / len(active_evals), 1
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
            avg_resp_score = round(
                sum(e["signals"]["scalingResponsivenessScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_elas_score = round(
                sum(e["signals"]["resourceElasticityScore"] for e in active_evals)
                / len(active_evals),
                3,
            )
            avg_stab_score = round(
                sum(e["signals"]["scalingStabilityScore"] for e in active_evals)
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
            overall_s_score = 0.0
            avg_drift_score = 0.0
            avg_fanout_score = 0.0
            avg_throughput_score = 0.0
            avg_resource_score = 0.0
            avg_anomaly_score = 0.0
            avg_resp_score = 0.0
            avg_elas_score = 0.0
            avg_stab_score = 0.0
            cluster_apdex = 0.0
            cluster_tail_ratio = 1.0

        cluster_op_rollup = self.compute_operational_performance_rollup(
            overall_p_score, overall_s_score
        )
        overall_op_score = cluster_op_rollup["overallOpScore"]

        drift_health = round(100.0 * (1.0 - avg_drift_score), 1)
        fanout_health = round(100.0 * (1.0 - avg_fanout_score), 1)
        throughput_health = round(100.0 * (1.0 - avg_throughput_score), 1)
        resource_health = round(100.0 * (1.0 - avg_resource_score), 1)
        anomaly_health = round(100.0 * (1.0 - avg_anomaly_score), 1)
        responsiveness_health = round(100.0 * (1.0 - avg_resp_score), 1)
        elasticity_health = round(100.0 * (1.0 - avg_elas_score), 1)
        stability_health = round(100.0 * (1.0 - avg_stab_score), 1)

        history_records = self._record_pscore_snapshot(
            overall_p_score,
            drift_health,
            fanout_health,
            anomaly_health,
            cluster_apdex,
            throughput_health=throughput_health,
            resource_health=resource_health,
            overall_sscore=overall_s_score,
            overall_op_score=overall_op_score,
            responsiveness_health=responsiveness_health,
            elasticity_health=elasticity_health,
            stability_health=stability_health,
        )
        maturity_score = self._maturity_score_from_history(history_records)

        eval_ms = round((time.perf_counter() - start_t) * 1000.0, 2)

        return {
            "engine": "Python 3.11 FastAPI 5-Component P-Score, 3-Component S-Score, AHP & XAI Recommendation Engine",
            "evaluatedAt": int(time.time() * 1000),
            "evaluationLatencyMs": eval_ms,
            "overallPScore": overall_p_score,
            "overallSScore": overall_s_score,
            "overallOpScore": overall_op_score,
            "maturityScore": maturity_score,
            "maturityTier": self.map_score_to_tier(maturity_score),
            "scalabilityMaturityTier": self.map_score_to_tier(overall_s_score),
            "opMaturityTier": cluster_op_rollup["maturityTier"],
            "opRubricRollup": cluster_op_rollup,
            "weights": weights,
            "scalabilityWeights": norm_scale_weights,
            "opAssessmentRubric": {
                "performanceTotalPct": sum(PERF_RUBRIC_WEIGHTS.values()),
                "scalabilityTotalPct": sum(SCALABILITY_RUBRIC_WEIGHTS.values()),
                "combinedTotalPct": sum(PERF_RUBRIC_WEIGHTS.values()) + sum(SCALABILITY_RUBRIC_WEIGHTS.values()),
                "performanceSubComponents": PERF_RUBRIC_WEIGHTS,
                "scalabilitySubComponents": SCALABILITY_RUBRIC_WEIGHTS,
            },
            "ahpValidation": ahp_info,
            "scalabilityAhpValidation": scalability_ahp_info,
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
            "clusterScalabilitySubScores": {
                "scalingResponsivenessHealthScore": responsiveness_health,
                "resourceElasticityHealthScore": elasticity_health,
                "scalingStabilityHealthScore": stability_health,
                "avgResponsivenessPenalty": avg_resp_score,
                "avgElasticityPenalty": avg_elas_score,
                "avgStabilityPenalty": avg_stab_score,
            },
            "pScoreHistory": history_records,
            "normalizationConfig": self.normalizer.get_config_summary(),
            "discoveredServices": discovery,
            "serviceEvaluations": service_evaluations,
            "recommendations": all_recommendations,
        }
