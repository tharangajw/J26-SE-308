"""
Centralized Feature Normalization Architecture (Single Source of Truth).

Ensures that both offline training (DeathStarBench dataset builder & trainer)
and live inference (Pandas preprocessing pipeline, Isolation Forest anomaly
detection, P-Score/S-Score engine, and JMeter traffic proxy) compute the exact
same 4-dimensional normalized feature vector:

    1. CPU Saturation:   CPU_norm     = clip(CPU_usage / CPU_limit, 0, 1)
    2. Memory Footprint: RAM_norm     = clip(RAM_usage / RAM_limit, 0, 1)
    3. P95 Latency SLO:  Latency_norm = clip(P95_latency / Latency_SLO, 0, 1)
    4. Error Rate:       ErrorRate    = clip(FailedRequests / TotalRequests, 0, 1)

Non-request infrastructure anomalies (OOM events, network packet drops,
network receive errors, memory failures, and raw Loki log counts) are kept
strictly separate as diagnostic signals and are NEVER mixed into request
ErrorRate.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

DEFAULT_SCHEMA_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "config",
    "normalization_schema.json",
)


def load_normalization_schema(schema_path: Optional[str] = None) -> Dict[str, Any]:
    """Loads the external versioned normalization schema JSON (Single Source of Truth)."""
    path = schema_path or os.environ.get("NORMALIZATION_SCHEMA_PATH") or DEFAULT_SCHEMA_PATH
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not data.get("schema_version") or not isinstance(data.get("features"), list):
        raise ValueError(f"Invalid normalization schema file: {path}")
    return data


_ACTIVE_SCHEMA = load_normalization_schema()
SCHEMA_VERSION: str = str(_ACTIVE_SCHEMA["schema_version"])
SCHEMA_FEATURES: List[str] = [str(f) for f in _ACTIVE_SCHEMA["features"]]
NORMALIZATION_SPEC: Dict[str, str] = {
    str(k): str(v) for k, v in (_ACTIVE_SCHEMA.get("normalization") or {}).items()
}
DATASET_COLUMN_ALIASES: Dict[str, str] = {
    str(k): str(v) for k, v in (_ACTIVE_SCHEMA.get("dataset_column_aliases") or {}).items()
}
CANONICAL_FEATURE_COLUMNS: List[str] = [
    DATASET_COLUMN_ALIASES.get(feat, feat) for feat in SCHEMA_FEATURES
]

_SCHEMA_DEFAULTS = _ACTIVE_SCHEMA.get("defaults") or {}
_SCHEMA_VALIDATION = _ACTIVE_SCHEMA.get("validation") or {}

DEFAULT_CPU_LIMIT_MILLICORES = float(
    os.environ.get(
        "DEFAULT_CPU_LIMIT_MILLICORES",
        str(_SCHEMA_DEFAULTS.get("cpuLimitMillicores", 1000.0)),
    )
)
DEFAULT_MEMORY_LIMIT_MB = float(
    os.environ.get(
        "DEFAULT_MEMORY_LIMIT_MB",
        str(_SCHEMA_DEFAULTS.get("memoryLimitMB", 512.0)),
    )
)
DEFAULT_LATENCY_SLO_MS = float(
    os.environ.get(
        "DEFAULT_LATENCY_SLO_MS",
        str(_SCHEMA_DEFAULTS.get("latencySloMs", 200.0)),
    )
)
SLO_BASELINE_MULTIPLIER = float(
    os.environ.get(
        "SLO_BASELINE_MULTIPLIER",
        str(_SCHEMA_DEFAULTS.get("sloBaselineMultiplier", 4.0)),
    )
)
DEFAULT_CPU_BUDGET_MILLICORES_PER_RPS = float(
    os.environ.get(
        "DEFAULT_CPU_BUDGET_MILLICORES_PER_RPS",
        str(_SCHEMA_DEFAULTS.get("cpuBudgetMillicoresPerRps", 10.0)),
    )
)
DEFAULT_MEMORY_BUDGET_MB_PER_RPS = float(
    os.environ.get(
        "DEFAULT_MEMORY_BUDGET_MB_PER_RPS",
        str(_SCHEMA_DEFAULTS.get("memoryBudgetMBPerRps", 5.0)),
    )
)
RATIO_MIN = float(_SCHEMA_VALIDATION.get("min_ratio", 0.0))
RATIO_MAX = float(_SCHEMA_VALIDATION.get("max_ratio", 1.0))
NOMINAL_HEALTHY_BOUNDS: List[float] = [
    float(v)
    for v in (_SCHEMA_VALIDATION.get("nominal_healthy_bounds") or [0.35, 0.35, 0.35, 0.02])
]
_SCHEMA_CAUSAL = _ACTIVE_SCHEMA.get("causal_rolling") or {}
CAUSAL_ROLLING_FEATURES: List[str] = [
    str(f)
    for f in (
        _SCHEMA_CAUSAL.get("features")
        or [
            "cpu_rel_norm_roll",
            "mem_rel_norm_roll",
            "lat_rel_norm_roll",
            "tail_amp_norm_roll",
        ]
    )
]
CAUSAL_ROLLING_WINDOW_SEC: float = float(_SCHEMA_CAUSAL.get("window_seconds", 30.0))
CAUSAL_ROLLING_BUCKETS: int = int(_SCHEMA_CAUSAL.get("window_buckets", 6))


def validate_schema_compatibility(
    artifact_schema_version: Optional[str],
    artifact_features: Optional[Sequence[str]] = None,
    expected_schema_version: str = SCHEMA_VERSION,
    expected_features: Sequence[str] = SCHEMA_FEATURES,
) -> Tuple[bool, Optional[str]]:
    """
    Validates that a training model artifact or persisted training buffer uses the exact same
    schema_version and feature order as the live inference pipeline.
    """
    if artifact_schema_version is not None and str(artifact_schema_version) != str(expected_schema_version):
        return (
            False,
            f"Schema version mismatch: artifact='{artifact_schema_version}' != pipeline='{expected_schema_version}'",
        )
    if artifact_features is not None:
        art_list = [str(f) for f in artifact_features]
        exp_list = [str(f) for f in expected_features]
        alias_list = [DATASET_COLUMN_ALIASES.get(f, f) for f in exp_list]
        if art_list != exp_list and art_list != alias_list:
            return (
                False,
                f"Feature order mismatch: artifact={art_list} != expected={exp_list}",
            )
    return True, None


def validate_feature_vector(
    feature_input: Union[Sequence[Any], Dict[str, Any]],
    feature_names: Optional[Sequence[str]] = None,
    expected_features: Sequence[str] = SCHEMA_FEATURES,
    min_ratio: float = RATIO_MIN,
    max_ratio: float = RATIO_MAX,
) -> List[float]:
    """
    Strictly validates a 4-dimensional model input vector before Isolation Forest inference or retraining:
      1. All 4 features must be present (no missing telemetry silently hidden as 0.0).
      2. Exact training feature order must match when feature_names are supplied.
      3. Values must be numeric and finite (rejects None, NaN, +Inf, -Inf).
      4. Ratios must fall within valid operational bounds [min_ratio, max_ratio] (rejects negative/unexpected ratios).
    """
    exp_list = [str(f) for f in expected_features]
    alias_list = [DATASET_COLUMN_ALIASES.get(f, f) for f in exp_list]

    if isinstance(feature_input, dict):
        ordered: List[Any] = []
        missing: List[str] = []
        for canonical_name, alias_name in zip(exp_list, alias_list):
            if canonical_name in feature_input:
                val = feature_input[canonical_name]
            elif alias_name in feature_input:
                val = feature_input[alias_name]
            else:
                missing.append(canonical_name)
                continue
            if val is None:
                missing.append(canonical_name)
            else:
                ordered.append(val)
        if missing:
            raise ValueError(
                f"Missing required model input features: {', '.join(missing)}"
            )
        raw_values = ordered
    else:
        if feature_names is not None:
            names_list = [str(n) for n in feature_names]
            if names_list != exp_list and names_list != alias_list:
                raise ValueError(
                    f"Feature order mismatch: received {names_list}, expected {exp_list}"
                )
        raw_values = list(feature_input)
        if len(raw_values) != len(exp_list):
            raise ValueError(
                f"Model input must contain exactly {len(exp_list)} features ({', '.join(exp_list)}); got {len(raw_values)}"
            )

    validated: List[float] = []
    for idx, (fname, raw_val) in enumerate(zip(exp_list, raw_values)):
        if raw_val is None or isinstance(raw_val, bool):
            raise ValueError(f"Feature '{fname}' (index {idx}) is missing or non-numeric")
        try:
            val = float(raw_val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Feature '{fname}' (index {idx}) is not a valid float: {raw_val!r}") from exc
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"Feature '{fname}' (index {idx}) contains non-finite value ({val})")
        if val < min_ratio or val > max_ratio:
            raise ValueError(
                f"Feature '{fname}' (index {idx}) ratio {val} is outside valid bounds [{min_ratio}, {max_ratio}]"
            )
        validated.append(val)

    return validated


def _canonical_service_key(service_id: str) -> str:
    """Normalizes a service identifier by stripping replica suffixes (e.g. order-service-1 -> order-service)."""
    clean = str(service_id or "").strip().lower()
    if not clean:
        return ""
    stripped = re.sub(r"-\d+$", "", clean)
    return stripped or clean


@dataclass(frozen=True)
class ServiceNormalizationProfile:
    """Per-service resource limits and latency SLO target used for relative normalization."""

    cpu_limit_millicores: float = DEFAULT_CPU_LIMIT_MILLICORES
    memory_limit_mb: float = DEFAULT_MEMORY_LIMIT_MB
    latency_slo_ms: float = DEFAULT_LATENCY_SLO_MS
    source: str = "default"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cpuLimitMillicores": round(float(self.cpu_limit_millicores), 2),
            "memoryLimitMB": round(float(self.memory_limit_mb), 2),
            "latencySloMs": round(float(self.latency_slo_ms), 2),
            "source": self.source,
        }


@dataclass(frozen=True)
class DiagnosticSignals:
    """Infrastructure failure signals kept strictly separate from HTTP request ErrorRate."""

    oom_events: float = 0.0
    network_packet_drops: float = 0.0
    network_receive_errors: float = 0.0
    memory_failures: float = 0.0
    loki_error_logs: int = 0
    loki_total_logs: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "oomEvents": round(float(self.oom_events), 4),
            "networkPacketDrops": round(float(self.network_packet_drops), 4),
            "networkReceiveErrors": round(float(self.network_receive_errors), 4),
            "memoryFailures": round(float(self.memory_failures), 4),
            "lokiErrorLogs": int(self.loki_error_logs),
            "lokiTotalLogs": int(self.loki_total_logs),
            "hasInfraFaults": bool(
                self.oom_events > 0
                or self.network_packet_drops > 0
                or self.network_receive_errors > 0
                or self.memory_failures > 0
            ),
        }


@dataclass(frozen=True)
class NormalizedFeatureResult:
    """Output bundle from centralized feature normalization."""

    service_id: str
    cpu_norm: float
    memory_norm: float
    latency_norm: float
    error_rate: float
    failed_requests: float
    total_requests: float
    profile: ServiceNormalizationProfile
    diagnostics: DiagnosticSignals
    schema_version: str = SCHEMA_VERSION
    missing_features: Tuple[str, ...] = ()

    @property
    def telemetry_complete(self) -> bool:
        return len(self.missing_features) == 0

    @property
    def feature_vector(self) -> List[float]:
        return [
            self.cpu_norm,
            self.memory_norm,
            self.latency_norm,
            self.error_rate,
        ]

    @property
    def feature_dict(self) -> Dict[str, float]:
        return dict(zip(SCHEMA_FEATURES, self.feature_vector))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "serviceId": self.service_id,
            "telemetryComplete": self.telemetry_complete,
            "missingFeatures": list(self.missing_features),
            "featureOrder": list(SCHEMA_FEATURES),
            "featureVector": self.feature_vector,
            "features": {
                "cpu_utilization": self.cpu_norm,
                "memory_utilization": self.memory_norm,
                "p95_latency_ratio": self.latency_norm,
                "request_error_rate": self.error_rate,
                "cpu_norm": self.cpu_norm,
                "memory_norm": self.memory_norm,
                "latency_norm": self.latency_norm,
                "error_rate": self.error_rate,
            },
            "requestErrors": {
                "failedRequests": round(float(self.failed_requests), 4),
                "totalRequests": round(float(self.total_requests), 4),
                "errorRate": self.error_rate,
            },
            "profile": self.profile.to_dict(),
            "diagnostics": self.diagnostics.to_dict(),
        }


# ---------------------------------------------------------------------------
# Pure canonical scalar formulas (Single Source of Truth)
# ---------------------------------------------------------------------------


def normalize_cpu(
    cpu_usage: float,
    cpu_limit: float = DEFAULT_CPU_LIMIT_MILLICORES,
    decimals: int = 4,
) -> float:
    """A. CPU Saturation: CPU_norm = clip(CPU_usage / CPU_limit, 0, 1)."""
    limit = float(cpu_limit) if cpu_limit and float(cpu_limit) > 0.0 else DEFAULT_CPU_LIMIT_MILLICORES
    usage = max(0.0, float(cpu_usage or 0.0))
    return round(float(np.clip(usage / limit, 0.0, 1.0)), decimals)


def normalize_memory(
    memory_usage: float,
    memory_limit: float = DEFAULT_MEMORY_LIMIT_MB,
    decimals: int = 4,
) -> float:
    """B. Memory Footprint: RAM_norm = clip(RAM_usage / RAM_limit, 0, 1)."""
    limit = float(memory_limit) if memory_limit and float(memory_limit) > 0.0 else DEFAULT_MEMORY_LIMIT_MB
    usage = max(0.0, float(memory_usage or 0.0))
    return round(float(np.clip(usage / limit, 0.0, 1.0)), decimals)


def normalize_latency(
    p95_latency_ms: float,
    latency_slo_ms: float = DEFAULT_LATENCY_SLO_MS,
    decimals: int = 4,
) -> float:
    """C. P95 Latency (SLO-based): Latency_norm = clip(P95_latency / Latency_SLO, 0, 1)."""
    slo = float(latency_slo_ms) if latency_slo_ms and float(latency_slo_ms) > 0.0 else DEFAULT_LATENCY_SLO_MS
    latency = max(0.0, float(p95_latency_ms or 0.0))
    return round(float(np.clip(latency / slo, 0.0, 1.0)), decimals)


def derive_service_latency_slo(
    baseline_p95_ms: float,
    min_slo_ms: float = DEFAULT_LATENCY_SLO_MS,
    multiplier: float = SLO_BASELINE_MULTIPLIER,
) -> float:
    """
    Derives a workload-calibrated service latency SLO from a causal steady-state P95 baseline:
      Latency_SLO = max(min_slo_ms, multiplier * baseline_p95_ms)
    With multiplier=4.0, normal steady-state operation lands around ~0.25 of SLO across both
    end-to-end DeathStarBench workflows and fast single-hop live microservices, preventing
    ceiling saturation at 1.0 and avoiding train/inference distribution shift.
    """
    floor = max(1.0, float(min_slo_ms or DEFAULT_LATENCY_SLO_MS))
    base = max(0.0, float(baseline_p95_ms or 0.0))
    mult = max(1.0, float(multiplier or SLO_BASELINE_MULTIPLIER))
    return round(max(floor, base * mult), 2)


def compute_causal_relative_features(
    cpu_norm: float,
    mem_norm: float,
    p95_ms: float,
    p50_ms: float,
    base_cpu: float,
    base_mem: float,
    base_p95: float,
    base_p50: float,
    decimals: int = 5,
) -> List[float]:
    """
    Single Source of Truth for Causal Baseline-Calibrated relative features used by BOTH
    offline DeathStarBench training (build_p_score_dataset.py / train_and_evaluate.py) and
    live streaming inference (CausalRollingCalibrator in pscore_engine.py / server.py):

      1. cpu_rel_norm  = clip((cpu_norm / base_cpu - 0.5) / 2.0, 0, 1)
      2. mem_rel_norm  = clip((mem_norm / base_mem - 0.5) / 2.0, 0, 1)
      3. lat_rel_norm  = clip(log1p(max(0, (0.5*p50_ratio + 0.5*p95_ratio) - 0.8)) / log1p(12.0), 0, 1)
      4. tail_amp_norm = clip(log1p(max(0, p95_ms / max(1.0, p50_ms) - 1.0)) / log1p(20.0), 0, 1)

    Log-compressed latency and tail ratios prevent ceiling saturation at 1.0 during severe
    memory/network latency explosions (e.g., 1s -> 85s) while staying sensitive to 2x-6x drift.
    """
    safe_base_cpu = max(0.02, float(base_cpu or 0.02))
    safe_base_mem = max(0.02, float(base_mem or 0.02))
    safe_base_p95 = max(5.0, float(base_p95 or 5.0))
    safe_p95 = max(0.0, float(p95_ms or 0.0))
    safe_p50 = max(0.0, float(p50_ms or 0.0)) if (p50_ms and float(p50_ms) > 0.0) else safe_p95
    safe_base_p50 = max(1.0, float(base_p50 or safe_base_p95))

    cpu_ratio = max(0.0, float(cpu_norm or 0.0)) / safe_base_cpu
    mem_ratio = max(0.0, float(mem_norm or 0.0)) / safe_base_mem
    p95_ratio = safe_p95 / safe_base_p95
    p50_ratio = safe_p50 / safe_base_p50
    blended_lat_ratio = 0.5 * p50_ratio + 0.5 * p95_ratio

    cpu_rel_norm = float(np.clip((cpu_ratio - 0.5) / 2.0, 0.0, 1.0))
    mem_rel_norm = float(np.clip((mem_ratio - 0.5) / 2.0, 0.0, 1.0))
    lat_rel_norm = float(
        np.clip(math.log1p(max(0.0, blended_lat_ratio - 0.8)) / math.log1p(12.0), 0.0, 1.0)
    )
    tail_amp_norm = float(
        np.clip(
            math.log1p(max(0.0, safe_p95 / max(1.0, safe_p50) - 1.0)) / math.log1p(20.0),
            0.0,
            1.0,
        )
    )

    return [
        round(cpu_rel_norm, decimals),
        round(mem_rel_norm, decimals),
        round(lat_rel_norm, decimals),
        round(tail_amp_norm, decimals),
    ]


class CausalRollingCalibrator:
    """
    Maintains a strictly causal (past-only) per-service warm-up baseline and 30-second
    rolling feature window for live microservice inference, producing the exact same
    4D causal rolling vector [cpu_rel_norm_roll, mem_rel_norm_roll, lat_rel_norm_roll,
    tail_amp_norm_roll] trained by train_and_evaluate.py.
    """

    def __init__(
        self,
        window_sec: float = CAUSAL_ROLLING_WINDOW_SEC,
        max_samples: int = CAUSAL_ROLLING_BUCKETS,
        baseline_ema_alpha: float = 0.05,
    ) -> None:
        self.window_sec = max(5.0, float(window_sec))
        self.max_samples = max(1, int(max_samples))
        self.baseline_ema_alpha = float(baseline_ema_alpha)
        self._baselines: Dict[str, Dict[str, float]] = {}
        self._windows: Dict[str, List[Dict[str, Any]]] = {}

    def observe(
        self,
        service_id: str,
        cpu_norm: float,
        mem_norm: float,
        p95_ms: float,
        p50_ms: Optional[float] = None,
        uptime_sec: float = 120.0,
        now_sec: Optional[float] = None,
    ) -> List[float]:
        """
        Records a live normalized observation, updates the causal baseline only on healthy
        nominal samples (preventing spike poisoning), and returns the 30s causal rolling mean.
        """
        import time as _time

        ts = float(now_sec) if now_sec is not None else _time.time()
        eff_p95 = max(0.5, float(p95_ms or 0.0))
        eff_p50 = float(p50_ms) if (p50_ms is not None and float(p50_ms) > 0.0) else eff_p95
        eff_cpu = max(0.0, float(cpu_norm or 0.0))
        eff_mem = max(0.0, float(mem_norm or 0.0))

        window = self._windows.setdefault(service_id, [])
        if (
            uptime_sec < 90.0
            or (window and window[-1]["uptime_sec"] < 90.0)
            or (window and uptime_sec < window[-1]["uptime_sec"])
        ):
            window.clear()

        base = self._baselines.get(service_id)
        if base is None:
            # Initialize baseline from first observed steady-state sample (clamped to healthy floor/cap
            # so booting mid-spike does not poison the baseline)
            base = {
                "cpu": max(0.02, min(0.35, eff_cpu if eff_cpu > 0.0 else 0.15)),
                "mem": max(0.02, min(0.35, eff_mem if eff_mem > 0.0 else 0.15)),
                "p95": max(5.0, min(100.0, eff_p95)),
                "p50": max(1.0, min(80.0, eff_p50)),
            }
            self._baselines[service_id] = base

        rel_vec = compute_causal_relative_features(
            cpu_norm=eff_cpu,
            mem_norm=eff_mem,
            p95_ms=eff_p95,
            p50_ms=eff_p50,
            base_cpu=base["cpu"],
            base_mem=base["mem"],
            base_p95=base["p95"],
            base_p50=base["p50"],
            decimals=4,
        )

        # Slowly adapt causal baseline ONLY when observation is clearly healthy & nominal
        if (
            uptime_sec >= 90.0
            and eff_cpu <= NOMINAL_HEALTHY_BOUNDS[0]
            and eff_mem <= NOMINAL_HEALTHY_BOUNDS[1]
            and rel_vec[2] <= 0.35
        ):
            a = self.baseline_ema_alpha
            base["cpu"] = max(0.02, (1.0 - a) * base["cpu"] + a * max(0.02, eff_cpu))
            base["mem"] = max(0.02, (1.0 - a) * base["mem"] + a * max(0.02, eff_mem))
            base["p95"] = max(5.0, (1.0 - a) * base["p95"] + a * eff_p95)
            base["p50"] = max(1.0, (1.0 - a) * base["p50"] + a * eff_p50)

        cutoff = ts - self.window_sec
        window[:] = [s for s in window if s["ts"] >= cutoff]
        window.append({"ts": ts, "vec": rel_vec, "uptime_sec": float(uptime_sec)})
        if len(window) > self.max_samples:
            del window[0 : len(window) - self.max_samples]

        rolling_mean = np.mean([s["vec"] for s in window], axis=0)
        return [round(float(v), 4) for v in rolling_mean]

    def get_baseline(self, service_id: str) -> Optional[Dict[str, float]]:
        b = self._baselines.get(service_id)
        return dict(b) if b else None


def normalize_error_rate(
    failed_requests: float,
    total_requests: float,
    decimals: int = 4,
) -> float:
    """D. Request-Based Error Rate: ErrorRate = clip(FailedRequests / TotalRequests, 0, 1)."""
    total = float(total_requests or 0.0)
    failed = max(0.0, float(failed_requests or 0.0))
    if total <= 0.0:
        return 0.0
    return round(float(np.clip(failed / total, 0.0, 1.0)), decimals)


def parse_k8s_cpu_millicores(raw_value: Any) -> Optional[float]:
    """Parses Kubernetes CPU limit strings (e.g. '500m', '1', '1.5', '2000m') into millicores."""
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        val = float(raw_value)
        return val if val > 0 else None
    text = str(raw_value).strip()
    if not text:
        return None
    try:
        if text.endswith("m"):
            val = float(text[:-1])
        elif text.endswith("n"):
            val = float(text[:-1]) / 1_000_000.0
        else:
            val = float(text) * 1000.0
        return val if val > 0 else None
    except ValueError:
        return None


def parse_k8s_memory_mb(raw_value: Any) -> Optional[float]:
    """Parses Kubernetes memory limit strings (e.g. '512Mi', '1Gi', '256M') into MB."""
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        val = float(raw_value)
        return val if val > 0 else None
    text = str(raw_value).strip()
    if not text:
        return None
    try:
        if text.endswith("Gi"):
            val = float(text[:-2]) * 1024.0
        elif text.endswith("Mi"):
            val = float(text[:-2])
        elif text.endswith("Ki"):
            val = float(text[:-2]) / 1024.0
        elif text.endswith("G"):
            val = float(text[:-1]) * 1000.0
        elif text.endswith("M"):
            val = float(text[:-1])
        elif text.endswith("K"):
            val = float(text[:-1]) / 1000.0
        else:
            # Raw bytes -> MiB
            val = float(text) / (1024.0 * 1024.0)
        return val if val > 0 else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Centralized Normalizer Class
# ---------------------------------------------------------------------------


class FeatureNormalizer:
    """
    Shared feature normalizer managing per-service resource limits, latency SLOs,
    canonical 4D vector extraction, and diagnostic separation.
    """

    def __init__(
        self,
        default_cpu_limit_millicores: Optional[float] = None,
        default_memory_limit_mb: Optional[float] = None,
        default_latency_slo_ms: Optional[float] = None,
        service_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        config_path: Optional[str] = None,
        schema_path: Optional[str] = None,
    ) -> None:
        schema = load_normalization_schema(schema_path)
        self.schema_version: str = str(schema["schema_version"])
        self.feature_order: List[str] = [str(f) for f in schema["features"]]
        self.normalization_spec: Dict[str, str] = {
            str(k): str(v) for k, v in (schema.get("normalization") or {}).items()
        }
        schema_defaults = schema.get("defaults") or {}
        schema_validation = schema.get("validation") or {}
        self.ratio_min: float = float(schema_validation.get("min_ratio", RATIO_MIN))
        self.ratio_max: float = float(schema_validation.get("max_ratio", RATIO_MAX))
        self.nominal_healthy_bounds: List[float] = [
            float(v)
            for v in (schema_validation.get("nominal_healthy_bounds") or NOMINAL_HEALTHY_BOUNDS)
        ]

        cpu_def = (
            float(default_cpu_limit_millicores)
            if default_cpu_limit_millicores is not None
            else float(schema_defaults.get("cpuLimitMillicores", DEFAULT_CPU_LIMIT_MILLICORES))
        )
        mem_def = (
            float(default_memory_limit_mb)
            if default_memory_limit_mb is not None
            else float(schema_defaults.get("memoryLimitMB", DEFAULT_MEMORY_LIMIT_MB))
        )
        slo_def = (
            float(default_latency_slo_ms)
            if default_latency_slo_ms is not None
            else float(schema_defaults.get("latencySloMs", DEFAULT_LATENCY_SLO_MS))
        )

        self.default_profile = ServiceNormalizationProfile(
            cpu_limit_millicores=max(1.0, cpu_def),
            memory_limit_mb=max(1.0, mem_def),
            latency_slo_ms=max(1.0, slo_def),
            source=f"schema_v{self.schema_version}",
        )
        self._service_profiles: Dict[str, ServiceNormalizationProfile] = {}

        if isinstance(schema.get("services"), dict) and schema["services"]:
            self._ingest_profile_dict(schema["services"], source=f"schema_v{self.schema_version}")

        # 1. Load optional JSON config file if present
        default_cfg_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "data",
            "service_slo_config.json",
        )
        resolved_cfg_path = config_path or os.environ.get("SERVICE_SLO_CONFIG_PATH") or default_cfg_path
        if resolved_cfg_path and os.path.exists(resolved_cfg_path):
            try:
                with open(resolved_cfg_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self._ingest_profile_dict(loaded, source="config_file")
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass

        # 2. Load optional JSON env var overrides (SERVICE_NORMALIZATION_CONFIG)
        env_raw = os.environ.get("SERVICE_NORMALIZATION_CONFIG", "").strip()
        if env_raw:
            try:
                parsed = json.loads(env_raw)
                if isinstance(parsed, dict):
                    self._ingest_profile_dict(parsed, source="env_config")
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        # 3. Apply explicit constructor profiles
        if service_profiles:
            self._ingest_profile_dict(service_profiles, source="explicit_config")

    def _ingest_profile_dict(
        self, profiles: Dict[str, Any], source: str = "config"
    ) -> None:
        defaults = profiles.get("defaults")
        if isinstance(defaults, dict):
            self.default_profile = ServiceNormalizationProfile(
                cpu_limit_millicores=max(
                    1.0,
                    float(
                        defaults.get("cpuLimitMillicores")
                        or defaults.get("cpu_limit_millicores")
                        or self.default_profile.cpu_limit_millicores
                    ),
                ),
                memory_limit_mb=max(
                    1.0,
                    float(
                        defaults.get("memoryLimitMB")
                        or defaults.get("memory_limit_mb")
                        or self.default_profile.memory_limit_mb
                    ),
                ),
                latency_slo_ms=max(
                    1.0,
                    float(
                        defaults.get("latencySloMs")
                        or defaults.get("latency_slo_ms")
                        or self.default_profile.latency_slo_ms
                    ),
                ),
                source=source,
            )

        services_map = profiles.get("services") if isinstance(profiles.get("services"), dict) else profiles
        for raw_svc, entry in services_map.items():
            if raw_svc == "defaults" or not isinstance(entry, dict):
                continue
            self.set_service_profile(
                service_id=raw_svc,
                cpu_limit_millicores=entry.get("cpuLimitMillicores", entry.get("cpu_limit_millicores")),
                memory_limit_mb=entry.get("memoryLimitMB", entry.get("memory_limit_mb")),
                latency_slo_ms=entry.get("latencySloMs", entry.get("latency_slo_ms")),
                source=source,
            )

    def set_service_profile(
        self,
        service_id: str,
        cpu_limit_millicores: Optional[float] = None,
        memory_limit_mb: Optional[float] = None,
        latency_slo_ms: Optional[float] = None,
        source: str = "service_config",
    ) -> ServiceNormalizationProfile:
        key = _canonical_service_key(service_id)
        existing = self._service_profiles.get(key, self.default_profile)
        profile = ServiceNormalizationProfile(
            cpu_limit_millicores=max(
                1.0,
                float(cpu_limit_millicores)
                if cpu_limit_millicores is not None and float(cpu_limit_millicores) > 0
                else existing.cpu_limit_millicores,
            ),
            memory_limit_mb=max(
                1.0,
                float(memory_limit_mb)
                if memory_limit_mb is not None and float(memory_limit_mb) > 0
                else existing.memory_limit_mb,
            ),
            latency_slo_ms=max(
                1.0,
                float(latency_slo_ms)
                if latency_slo_ms is not None and float(latency_slo_ms) > 0
                else existing.latency_slo_ms,
            ),
            source=source,
        )
        self._service_profiles[key] = profile
        return profile

    def resolve_profile(
        self,
        service_id: str,
        live_cpu_limit_millicores: Optional[float] = None,
        live_memory_limit_mb: Optional[float] = None,
        live_latency_slo_ms: Optional[float] = None,
    ) -> ServiceNormalizationProfile:
        """
        Resolves per-service limits & SLO with priority:
          1. Live Kubernetes/Docker resource limits from telemetry (if positive)
          2. Registered per-service profile (matching exact ID or canonical base name)
          3. Global default profile
        """
        raw_key = str(service_id or "").strip().lower()
        canon_key = _canonical_service_key(service_id)
        base = (
            self._service_profiles.get(raw_key)
            or self._service_profiles.get(canon_key)
            or self.default_profile
        )

        cpu_lim = base.cpu_limit_millicores
        mem_lim = base.memory_limit_mb
        lat_slo = base.latency_slo_ms
        sources = [base.source]

        if live_cpu_limit_millicores is not None and float(live_cpu_limit_millicores) > 0:
            cpu_lim = float(live_cpu_limit_millicores)
            sources.append("live_resource_limit")
        if live_memory_limit_mb is not None and float(live_memory_limit_mb) > 0:
            mem_lim = float(live_memory_limit_mb)
            if "live_resource_limit" not in sources:
                sources.append("live_resource_limit")
        if live_latency_slo_ms is not None and float(live_latency_slo_ms) > 0:
            lat_slo = float(live_latency_slo_ms)
            sources.append("live_slo")

        source_label = "+".join(dict.fromkeys(sources))
        return ServiceNormalizationProfile(
            cpu_limit_millicores=cpu_lim,
            memory_limit_mb=mem_lim,
            latency_slo_ms=lat_slo,
            source=source_label,
        )

    def normalize_metrics(
        self,
        service_id: str,
        cpu_usage_millicores: float,
        memory_usage_mb: float,
        p95_latency_ms: float,
        failed_requests: float = 0.0,
        total_requests: float = 0.0,
        live_cpu_limit_millicores: Optional[float] = None,
        live_memory_limit_mb: Optional[float] = None,
        live_latency_slo_ms: Optional[float] = None,
        diagnostics: Optional[DiagnosticSignals] = None,
        missing_features: Optional[Sequence[str]] = None,
        decimals: int = 4,
    ) -> NormalizedFeatureResult:
        """Normalizes raw metrics into the canonical 4D vector using per-service limits & SLO."""
        profile = self.resolve_profile(
            service_id=service_id,
            live_cpu_limit_millicores=live_cpu_limit_millicores,
            live_memory_limit_mb=live_memory_limit_mb,
            live_latency_slo_ms=live_latency_slo_ms,
        )
        cpu_norm = normalize_cpu(
            cpu_usage_millicores, profile.cpu_limit_millicores, decimals=decimals
        )
        mem_norm = normalize_memory(
            memory_usage_mb, profile.memory_limit_mb, decimals=decimals
        )
        lat_norm = normalize_latency(
            p95_latency_ms, profile.latency_slo_ms, decimals=decimals
        )
        err_rate = normalize_error_rate(
            failed_requests, total_requests, decimals=decimals
        )
        return NormalizedFeatureResult(
            service_id=service_id,
            cpu_norm=cpu_norm,
            memory_norm=mem_norm,
            latency_norm=lat_norm,
            error_rate=err_rate,
            failed_requests=max(0.0, float(failed_requests or 0.0)),
            total_requests=max(0.0, float(total_requests or 0.0)),
            profile=profile,
            diagnostics=diagnostics or DiagnosticSignals(),
            schema_version=self.schema_version,
            missing_features=tuple(missing_features or ()),
        )

    @staticmethod
    def _is_valid_number(value: Any) -> bool:
        if value is None or isinstance(value, bool):
            return False
        try:
            fval = float(value)
        except (TypeError, ValueError):
            return False
        return not (math.isnan(fval) or math.isinf(fval))

    def normalize_snapshot(
        self,
        service_id: str,
        snapshot: Dict[str, Any],
        extra_failed_requests: float = 0.0,
        extra_total_requests: float = 0.0,
        p95_latency_override_ms: Optional[float] = None,
        decimals: int = 4,
    ) -> NormalizedFeatureResult:
        """
        Extracts and normalizes the canonical 4D vector from a Telemetry Collector
        RawTelemetrySnapshot while separating OOM/packet-drop/log diagnostics
        and explicitly recording any missing required telemetry features (never
        silently hiding missing metrics as 0.0).
        """
        prom = snapshot.get("prometheus") or {}
        loki = snapshot.get("loki") or {}
        k8s = snapshot.get("k8s") or {}
        raw_diag = prom.get("diagnostics") or snapshot.get("diagnostics") or {}

        missing_features: List[str] = []

        raw_cpu = prom.get("cpuUsageMillicores")
        if self._is_valid_number(raw_cpu):
            cpu_usage = float(raw_cpu)
        else:
            cpu_usage = 0.0
            missing_features.append(self.feature_order[0])

        raw_mem = prom.get("memoryUsageMB")
        if self._is_valid_number(raw_mem):
            mem_usage = float(raw_mem)
        else:
            mem_usage = 0.0
            missing_features.append(self.feature_order[1])

        if p95_latency_override_ms is not None and self._is_valid_number(p95_latency_override_ms):
            p95_ms = float(p95_latency_override_ms)
        elif self._is_valid_number(prom.get("p95LatencyMs")):
            p95_ms = float(prom.get("p95LatencyMs"))
        elif self._is_valid_number(prom.get("avgResponseTimeMs")):
            p95_ms = float(prom.get("avgResponseTimeMs"))
        else:
            p95_ms = 0.0
            missing_features.append(self.feature_order[2])

        # Prefer live Kubernetes/Docker limits reported in k8s or prometheus snapshot
        live_cpu_limit = (
            k8s.get("cpuLimitMillicores")
            or prom.get("cpuLimitMillicores")
        )
        live_mem_limit = (
            k8s.get("memoryLimitMB")
            or prom.get("memoryLimitMB")
        )
        live_latency_slo = (
            k8s.get("latencySloMs")
            or prom.get("latencySloMs")
        )

        # Request-based Error Rate: FailedRequests / TotalRequests (strictly HTTP requests)
        raw_failed = prom.get("failedRequests")
        raw_total = prom.get("totalRequests")
        if (raw_failed is not None and not self._is_valid_number(raw_failed)) or (
            raw_total is not None and not self._is_valid_number(raw_total)
        ):
            missing_features.append(self.feature_order[3])
            prom_failed = 0.0
            prom_total = 0.0
        else:
            prom_failed = float(raw_failed or 0.0)
            prom_total = float(raw_total or 0.0)
            if prom_failed > 0.0 and prom_total <= 0.0 and float(extra_total_requests or 0.0) <= 0.0:
                # Failed requests exist without total request denominator: mark missing instead of hiding as 0.0
                missing_features.append(self.feature_order[3])

        failed_requests = max(0.0, prom_failed) + max(0.0, float(extra_failed_requests or 0.0))
        total_requests = max(0.0, prom_total) + max(0.0, float(extra_total_requests or 0.0))

        # Keep OOM events, network packet drops, memory failures, and Loki logs strictly as diagnostics
        diagnostics = DiagnosticSignals(
            oom_events=float(raw_diag.get("oomEvents") or 0.0),
            network_packet_drops=float(raw_diag.get("networkPacketDrops") or 0.0),
            network_receive_errors=float(raw_diag.get("networkReceiveErrors") or 0.0),
            memory_failures=float(raw_diag.get("memoryFailures") or 0.0),
            loki_error_logs=int(loki.get("errorCount") or 0),
            loki_total_logs=int(loki.get("totalCount") or 0),
        )

        return self.normalize_metrics(
            service_id=service_id,
            cpu_usage_millicores=cpu_usage,
            memory_usage_mb=mem_usage,
            p95_latency_ms=p95_ms,
            failed_requests=failed_requests,
            total_requests=total_requests,
            live_cpu_limit_millicores=float(live_cpu_limit) if live_cpu_limit else None,
            live_memory_limit_mb=float(live_mem_limit) if live_mem_limit else None,
            live_latency_slo_ms=float(live_latency_slo) if live_latency_slo else None,
            diagnostics=diagnostics,
            missing_features=missing_features,
            decimals=decimals,
        )

    def normalize_dataframe(
        self,
        df: pd.DataFrame,
        cpu_col: str = "cpu_usage_millicores",
        cpu_limit_col: Optional[str] = "cpu_limit_millicores",
        mem_col: str = "memory_usage_mb",
        mem_limit_col: Optional[str] = "memory_limit_mb",
        p95_col: str = "p95_latency_ms",
        slo_col: Optional[str] = "latency_slo_ms",
        failed_req_col: Optional[str] = "failed_requests",
        total_req_col: Optional[str] = "total_requests",
        latency_slo_ms: Optional[float] = None,
    ) -> pd.DataFrame:
        """
        Vectorized Pandas normalization using the exact same 4 canonical formulas
        for DeathStarBench training and offline batch evaluation.
        """
        out = df.copy()
        n = len(out)
        if n == 0:
            for col in CANONICAL_FEATURE_COLUMNS:
                out[col] = pd.Series(dtype=float)
            return out

        if cpu_col in out.columns:
            cpu_vals = pd.to_numeric(out[cpu_col], errors="coerce").fillna(0.0).to_numpy(dtype=float)
            if cpu_limit_col and cpu_limit_col in out.columns:
                cpu_lims = pd.to_numeric(out[cpu_limit_col], errors="coerce").fillna(
                    self.default_profile.cpu_limit_millicores
                ).to_numpy(dtype=float)
            else:
                cpu_lims = np.full(n, self.default_profile.cpu_limit_millicores, dtype=float)
            cpu_lims = np.where(cpu_lims > 0, cpu_lims, self.default_profile.cpu_limit_millicores)
            out["cpu_norm"] = np.round(np.clip(np.maximum(0.0, cpu_vals) / cpu_lims, 0.0, 1.0), 5)

        if mem_col in out.columns:
            mem_vals = pd.to_numeric(out[mem_col], errors="coerce").fillna(0.0).to_numpy(dtype=float)
            if mem_limit_col and mem_limit_col in out.columns:
                mem_lims = pd.to_numeric(out[mem_limit_col], errors="coerce").fillna(
                    self.default_profile.memory_limit_mb
                ).to_numpy(dtype=float)
            else:
                mem_lims = np.full(n, self.default_profile.memory_limit_mb, dtype=float)
            mem_lims = np.where(mem_lims > 0, mem_lims, self.default_profile.memory_limit_mb)
            out["memory_norm"] = np.round(np.clip(np.maximum(0.0, mem_vals) / mem_lims, 0.0, 1.0), 5)

        if p95_col in out.columns:
            p95_vals = pd.to_numeric(out[p95_col], errors="coerce").fillna(0.0).to_numpy(dtype=float)
            default_slo = float(latency_slo_ms) if latency_slo_ms and latency_slo_ms > 0 else self.default_profile.latency_slo_ms
            if slo_col and slo_col in out.columns:
                slos = pd.to_numeric(out[slo_col], errors="coerce").fillna(default_slo).to_numpy(dtype=float)
            else:
                slos = np.full(n, default_slo, dtype=float)
            slos = np.where(slos > 0, slos, default_slo)
            out["latency_norm"] = np.round(np.clip(np.maximum(0.0, p95_vals) / slos, 0.0, 1.0), 5)

        if (
            failed_req_col
            and total_req_col
            and failed_req_col in out.columns
            and total_req_col in out.columns
        ):
            failed = np.maximum(
                0.0,
                pd.to_numeric(out[failed_req_col], errors="coerce").fillna(0.0).to_numpy(dtype=float),
            )
            total = np.maximum(
                0.0,
                pd.to_numeric(out[total_req_col], errors="coerce").fillna(0.0).to_numpy(dtype=float),
            )
            err_arr = np.where(total > 0.0, np.clip(failed / np.where(total > 0.0, total, 1.0), 0.0, 1.0), 0.0)
            out["error_rate"] = np.round(err_arr, 5)
        elif "error_rate" not in out.columns:
            out["error_rate"] = 0.0

        return out

    def get_config_summary(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "features": list(self.feature_order),
            "datasetColumnAliases": dict(DATASET_COLUMN_ALIASES),
            "normalization": dict(self.normalization_spec),
            "formulas": {
                "cpu_utilization": "clip(CPU_usage / CPU_limit, 0, 1)",
                "memory_utilization": "clip(RAM_usage / RAM_limit, 0, 1)",
                "p95_latency_ratio": "clip(P95_latency / Latency_SLO, 0, 1)",
                "request_error_rate": "clip(FailedRequests / TotalRequests, 0, 1)",
            },
            "validation": {
                "min_ratio": self.ratio_min,
                "max_ratio": self.ratio_max,
                "nominal_healthy_bounds": list(self.nominal_healthy_bounds),
            },
            "diagnosticsSeparated": [
                "oomEvents",
                "networkPacketDrops",
                "networkReceiveErrors",
                "memoryFailures",
                "lokiErrorLogs",
            ],
            "defaults": self.default_profile.to_dict(),
            "serviceProfiles": {
                svc: prof.to_dict() for svc, prof in sorted(self._service_profiles.items())
            },
        }


_DEFAULT_NORMALIZER: Optional[FeatureNormalizer] = None


def get_default_normalizer() -> FeatureNormalizer:
    """Returns the process-wide singleton FeatureNormalizer (single source of truth)."""
    global _DEFAULT_NORMALIZER
    if _DEFAULT_NORMALIZER is None:
        _DEFAULT_NORMALIZER = FeatureNormalizer()
    return _DEFAULT_NORMALIZER
