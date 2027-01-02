import json
import logging
import os
import pickle
import time
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from typing import Dict, Any, List, Optional, Sequence, Union
from prefilter import PodStartupFilter
from feature_normalizer import (
    CAUSAL_ROLLING_FEATURES,
    NOMINAL_HEALTHY_BOUNDS,
    NORMALIZATION_SPEC,
    SCHEMA_FEATURES,
    SCHEMA_VERSION,
    get_default_normalizer,
    validate_feature_vector,
    validate_schema_compatibility,
)

logger = logging.getLogger(__name__)


# Unsupervised anomaly detection service combining scikit-learn Isolation Forest
# with a 90-second Kubernetes startup pre-filter and Explainable AI (XAI) attribution.
class AnomalyDetectionService:
    # Initializes model hyperparameters (contamination, n_estimators), sets up the startup
    # suppression filter, and loads pre-trained empirical artifacts or historical snapshots.
    def __init__(
        self,
        contamination: float = 0.05,
        n_estimators: int = 100,
        storage_path: Optional[str] = None,
        model_path: Optional[str] = None,
        benchmark_path: Optional[str] = None,
        strict_schema: bool = False,
    ):
        self.contamination = contamination
        self.n_estimators = n_estimators
        self.strict_schema = strict_schema
        normalizer = get_default_normalizer()
        self.schema_version: str = normalizer.schema_version
        self.schema_features: List[str] = list(normalizer.feature_order)
        self.normalization_spec: Dict[str, str] = dict(normalizer.normalization_spec)
        self.schema_validated: bool = True
        self.schema_mismatch_reason: Optional[str] = None
        self.loaded_artifact_schema_version: Optional[str] = None
        self.model = IsolationForest(
            contamination=self.contamination,
            n_estimators=self.n_estimators,
            random_state=42,
        )
        # Promoted Causal Baseline-Calibrated 30s-Rolling model for live streaming inference
        self.causal_rolling_model: Optional[IsolationForest] = None
        self.causal_baseline_medians = np.array([0.25, 0.25, 0.09, 0.08], dtype=float)
        self.causal_contamination: Optional[float] = None
        self.causal_feature_names: List[str] = list(CAUSAL_ROLLING_FEATURES)
        self.promoted_model_type: str = "canonical_4d"
        self.prefilter = PodStartupFilter(startup_window_sec=90.0)
        self.is_trained = False
        self.model_source = "reference_lattice"
        self.trained_samples_count = 0
        self.baseline_medians = np.array([0.15, 0.15, 0.10, 0.0])
        # One-sided degradation guard loaded from versioned schema config (never hardcoded)
        self.nominal_healthy_bounds = np.array(
            normalizer.nominal_healthy_bounds or NOMINAL_HEALTHY_BOUNDS, dtype=float
        )
        self.feature_names = [
            "CPU Saturation",
            "Memory Footprint",
            "P95 Latency Spike",
            "Error Rate Surge",
        ]
        default_data_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "data",
        )
        using_default_storage = storage_path is None
        self.storage_path = storage_path or os.path.join(
            default_data_dir,
            "real_training_samples.json",
        )
        self.model_path = (
            model_path
            if model_path is not None
            else (
                os.path.join(default_data_dir, "trained_isolation_forest.pkl")
                if using_default_storage
                else None
            )
        )
        self.benchmark_path = (
            benchmark_path
            if benchmark_path is not None
            else (
                os.path.join(default_data_dir, "benchmark_report.json")
                if using_default_storage
                else None
            )
        )
        self.real_training_samples: List[List[float]] = []
        self.max_training_samples = 1000
        self._samples_since_last_fit = 0
        self._samples_since_last_persist = 0
        self._last_fit_at = 0.0
        self._last_fit_sample_count = 0
        self.retrain_interval_seconds = 7 * 24 * 60 * 60

        # Live runtime tracking for Cao & Long 90s false-positive reduction calculation
        self.raw_outlier_count = 0
        self.suppressed_startup_outlier_count = 0

        self._load_and_fit_real_model()

    # Loads a pre-trained serialized Isolation Forest artifact if available and schema-compatible;
    # otherwise loads schema-compatible persisted telemetry samples or falls back to a reference lattice.
    def _load_and_fit_real_model(self) -> None:
        """Loads pre-trained model artifact or persisted telemetry vectors with schema version validation."""
        # 1. Load clean real training samples buffer if present and schema-compatible
        try:
            if os.path.exists(self.storage_path):
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                raw_rows: List[Any] = []
                if isinstance(loaded, dict):
                    buf_schema = loaded.get("schema_version")
                    buf_features = loaded.get("features")
                    ok, reason = validate_schema_compatibility(
                        buf_schema,
                        buf_features,
                        expected_schema_version=self.schema_version,
                        expected_features=self.schema_features,
                    )
                    if not ok:
                        logger.warning(
                            "Ignoring persisted training samples in %s due to schema mismatch: %s",
                            self.storage_path,
                            reason,
                        )
                        raw_rows = []
                    else:
                        raw_rows = loaded.get("samples") if isinstance(loaded.get("samples"), list) else []
                elif isinstance(loaded, list):
                    raw_rows = loaded

                clean_samples: List[List[float]] = []
                for row in raw_rows:
                    if isinstance(row, list) and len(row) == len(self.schema_features):
                        try:
                            clean_samples.append(
                                validate_feature_vector(row, expected_features=self.schema_features)
                            )
                        except ValueError:
                            continue
                self.real_training_samples = clean_samples
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            logger.exception("Unable to load persisted Isolation Forest training samples")
            self.real_training_samples = []

        # 2. Prefer pre-trained empirical DeathStarBench model artifact when present & schema-compatible
        if self.model_path and os.path.exists(self.model_path):
            try:
                with open(self.model_path, "rb") as f:
                    artifact = pickle.load(f)
                if isinstance(artifact, dict) and "model" in artifact:
                    art_schema = artifact.get("schema_version")
                    art_features = artifact.get("features")
                    ok, reason = validate_schema_compatibility(
                        art_schema,
                        art_features,
                        expected_schema_version=self.schema_version,
                        expected_features=self.schema_features,
                    )
                    if not ok:
                        logger.warning(
                            "Rejecting pre-trained Isolation Forest artifact %s: %s",
                            self.model_path,
                            reason,
                        )
                        self.schema_validated = False
                        self.schema_mismatch_reason = reason
                        self.loaded_artifact_schema_version = str(art_schema)
                    elif art_schema is None and self.strict_schema:
                        reason = (
                            f"Artifact {self.model_path} has no schema_version metadata "
                            f"(expected schema_version='{self.schema_version}')"
                        )
                        logger.warning("Rejecting unversioned artifact in strict mode: %s", reason)
                        self.schema_validated = False
                        self.schema_mismatch_reason = reason
                        self.loaded_artifact_schema_version = "unversioned_legacy"
                    else:
                        self.model = artifact["model"]
                        self.baseline_medians = np.array(
                            artifact.get("baseline_medians", [0.15, 0.15, 0.10, 0.0]),
                            dtype=float,
                        )
                        self.contamination = float(
                            artifact.get("contamination", self.contamination)
                        )
                        if artifact.get("causal_rolling_model") is not None:
                            self.causal_rolling_model = artifact["causal_rolling_model"]
                            self.causal_baseline_medians = np.array(
                                artifact.get("causal_baseline_medians", [0.25, 0.25, 0.09, 0.08]),
                                dtype=float,
                            )
                            self.causal_contamination = (
                                float(artifact["causal_contamination"])
                                if artifact.get("causal_contamination") is not None
                                else None
                            )
                            self.promoted_model_type = str(
                                artifact.get("promoted_model_type", "causal_rolling_promoted")
                            )
                        else:
                            self.promoted_model_type = str(
                                artifact.get("promoted_model_type", "canonical_4d")
                            )
                        self.trained_samples_count = int(
                            artifact.get("trained_samples_count", len(self.real_training_samples))
                        )
                        self.model_source = str(
                            artifact.get("model_source", "deathstarbench_trained")
                        )
                        self.loaded_artifact_schema_version = (
                            str(art_schema) if art_schema is not None else "unversioned_legacy"
                        )
                        self.schema_validated = art_schema is not None
                        self.schema_mismatch_reason = (
                            None
                            if art_schema is not None
                            else "Legacy artifact without schema_version metadata; re-run train_and_evaluate.py to stamp v"
                            + self.schema_version
                        )
                        self.is_trained = True
                        self._last_fit_sample_count = max(
                            self.trained_samples_count, len(self.real_training_samples)
                        )
                        try:
                            self._last_fit_at = os.path.getmtime(self.model_path)
                        except OSError:
                            self._last_fit_at = time.time()
                        return
            except Exception:
                logger.exception(
                    "Unable to load pre-trained Isolation Forest artifact; falling back to JSON samples"
                )

        if len(self.real_training_samples) >= 2:
            self._fit_on_samples(np.array(self.real_training_samples, dtype=float))
            self.model_source = "online_samples"
            self.trained_samples_count = len(self.real_training_samples)
            self._last_fit_sample_count = len(self.real_training_samples)
            self.loaded_artifact_schema_version = self.schema_version
            self.schema_validated = True
            try:
                self._last_fit_at = os.path.getmtime(self.storage_path)
            except OSError:
                self._last_fit_at = time.time()
        else:
            # Deterministic reference lattice across normal operational bounds [0.02..0.38]
            # used only until live container snapshots are ingested
            grid_vals = np.linspace(0.02, 0.38, 10)
            lattice = [
                [float(c), float(m), float(c * 0.8), 0.0]
                for c in grid_vals
                for m in grid_vals
            ]
            self.model.fit(np.array(lattice, dtype=float))
            self.model_source = "reference_lattice"
            self.trained_samples_count = 0
            self.loaded_artifact_schema_version = self.schema_version
            self.is_trained = True

    @property
    def has_causal_rolling_model(self) -> bool:
        return self.causal_rolling_model is not None

    def attach_causal_rolling_model(
        self,
        causal_service: "AnomalyDetectionService",
        promoted_model_type: str = "causal_rolling_promoted",
    ) -> None:
        """Promotes a fitted Causal Baseline-Calibrated 30s-Rolling model for live streaming inference."""
        self.causal_rolling_model = causal_service.model
        self.causal_baseline_medians = np.array(causal_service.baseline_medians, dtype=float)
        self.causal_contamination = float(causal_service.contamination)
        self.promoted_model_type = promoted_model_type

    def save_trained_artifact(
        self,
        model_path: Optional[str] = None,
        trained_samples_count: Optional[int] = None,
        model_source: str = "deathstarbench_trained",
        benchmark_report: Optional[Dict[str, Any]] = None,
        benchmark_path: Optional[str] = None,
    ) -> None:
        """Persists the fitted Isolation Forest model(s) stamped with schema_version & feature order."""
        target_model = model_path or self.model_path
        if target_model:
            os.makedirs(os.path.dirname(target_model), exist_ok=True)
            count = (
                int(trained_samples_count)
                if trained_samples_count is not None
                else max(self.trained_samples_count, len(self.real_training_samples))
            )
            payload = {
                "schema_version": self.schema_version,
                "features": list(self.schema_features),
                "causal_features": list(self.causal_feature_names),
                "normalization": dict(self.normalization_spec),
                "model": self.model,
                "baseline_medians": self.baseline_medians.tolist(),
                "contamination": self.contamination,
                "causal_rolling_model": self.causal_rolling_model,
                "causal_baseline_medians": self.causal_baseline_medians.tolist(),
                "causal_contamination": self.causal_contamination,
                "promoted_model_type": self.promoted_model_type,
                "trained_samples_count": count,
                "model_source": model_source,
                "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            with open(target_model, "wb") as f:
                pickle.dump(payload, f)
            self.model_source = model_source
            self.trained_samples_count = count
            self.loaded_artifact_schema_version = self.schema_version
            self.schema_validated = True
            self.schema_mismatch_reason = None

        target_bench = benchmark_path or self.benchmark_path
        if benchmark_report is not None and target_bench:
            os.makedirs(os.path.dirname(target_bench), exist_ok=True)
            with open(target_bench, "w", encoding="utf-8") as f:
                json.dump(benchmark_report, f, indent=2)

    def load_benchmark_report(self) -> Optional[Dict[str, Any]]:
        """Loads the persisted empirical benchmark report generated by train_and_evaluate.py."""
        if not self.benchmark_path or not os.path.exists(self.benchmark_path):
            return None
        try:
            with open(self.benchmark_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    # Fits the Isolation Forest with verified training observations
    # and computes feature median baselines for subsequent XAI attribution.
    def _fit_on_samples(self, data: np.ndarray) -> None:
        if len(data) < 2:
            return
        self.model.fit(data)
        self.baseline_medians = np.median(data, axis=0)
        self.trained_samples_count = int(len(data))
        self.is_trained = True

    # Persists collected real telemetry vectors in a versioned schema envelope
    # so 7-day retraining always enforces the exact same feature definitions across restarts.
    def _persist_training_samples(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.storage_path), exist_ok=True)
            envelope = {
                "schema_version": self.schema_version,
                "features": list(self.schema_features),
                "normalization": dict(self.normalization_spec),
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "samples": self.real_training_samples,
            }
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump(envelope, f)
        except OSError:
            logger.exception("Unable to persist Isolation Forest training samples")

    # Ingests schema-validated live telemetry vectors outside the 90s startup window into an online buffer
    # and runs 7-day distribution-adaptation retraining strictly under the same feature schema.
    def record_real_telemetry_sample(
        self,
        feature_vector: Union[Sequence[Any], Dict[str, Any]],
        pod_uptime_sec: float,
        schema_version: Optional[str] = None,
        feature_names: Optional[Sequence[str]] = None,
    ) -> bool:
        """
        Records a validated normalized telemetry vector (outside the 90s startup window)
        under the active feature schema and runs 7-day retraining for distribution adaptation.
        Returns True if the sample was accepted into the retraining buffer.
        """
        ok, reason = validate_schema_compatibility(
            schema_version,
            feature_names,
            expected_schema_version=self.schema_version,
            expected_features=self.schema_features,
        )
        if not ok:
            logger.warning("Rejected retraining sample due to schema mismatch: %s", reason)
            return False

        if self.prefilter.is_in_startup_window(pod_uptime_sec):
            return False

        try:
            validated = validate_feature_vector(
                feature_vector,
                feature_names=feature_names,
                expected_features=self.schema_features,
            )
        except ValueError as exc:
            logger.warning("Rejected invalid retraining sample: %s", exc)
            return False

        if all(float(v) <= 0.0 for v in validated):
            return False

        clean_vec = [round(float(v), 4) for v in validated]
        self.real_training_samples.append(clean_vec)
        if len(self.real_training_samples) > self.max_training_samples:
            del self.real_training_samples[
                0 : len(self.real_training_samples) - self.max_training_samples
            ]

        self._samples_since_last_fit += 1
        self._samples_since_last_persist += 1
        now = time.time()
        has_bootstrap_data = (
            self._last_fit_sample_count == 0 and len(self.real_training_samples) >= 20
        )
        weekly_retrain_due = (
            self._last_fit_at > 0
            and now - self._last_fit_at >= self.retrain_interval_seconds
            and self._samples_since_last_fit > 0
        )
        if has_bootstrap_data or weekly_retrain_due:
            self._fit_on_samples(np.array(self.real_training_samples, dtype=float))
            self._persist_training_samples()
            if self.model_path:
                self.save_trained_artifact(
                    model_path=self.model_path,
                    trained_samples_count=len(self.real_training_samples),
                    model_source="online_weekly_retrained" if weekly_retrain_due else "online_bootstrapped",
                )
            self._samples_since_last_fit = 0
            self._last_fit_at = now
            self._last_fit_sample_count = len(self.real_training_samples)
            self._samples_since_last_persist = 0
        elif self._samples_since_last_persist >= 5:
            self._persist_training_samples()
            self._samples_since_last_persist = 0
        return True

    # Implements Explainable AI (XAI) via single-feature ablation to determine percentage
    # contributions of CPU, RAM, latency, and error rate, identifying the root-cause driver.
    def compute_feature_attributions(
        self,
        feature_vector: list,
        full_decision_score: float,
        model_override: Optional[IsolationForest] = None,
        medians_override: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """
        Explainable AI (XAI): Computes marginal feature attribution percentages
        by ablating each feature to its normal operational median and measuring
        the Isolation Forest decision-function shift + magnitude exceedance.
        """
        active_model = model_override or self.model
        active_medians = medians_override if medians_override is not None else self.baseline_medians
        vec = np.array(feature_vector, dtype=float)
        raw_impacts = np.zeros(4, dtype=float)

        for i in range(4):
            ablated = vec.copy()
            ablated[i] = active_medians[i]
            ablated_score = float(active_model.decision_function(ablated.reshape(1, -1))[0])
            marginal_shift = max(0.0, ablated_score - full_decision_score)
            exceedance = max(0.0, vec[i] - active_medians[i])
            raw_impacts[i] = marginal_shift * 2.5 + exceedance + (vec[i] * 0.15)

        total = float(np.sum(raw_impacts))
        if total <= 1e-6:
            pcts = [25.0, 25.0, 25.0, 25.0]
        else:
            pcts = [round(float(w / total * 100.0), 1) for w in raw_impacts]
            diff = round(100.0 - sum(pcts), 1)
            max_idx = int(np.argmax(pcts))
            pcts[max_idx] = round(pcts[max_idx] + diff, 1)

        dominant_idx = int(np.argmax(pcts))
        return {
            "cpuPercent": pcts[0],
            "memoryPercent": pcts[1],
            "latencyPercent": pcts[2],
            "errorPercent": pcts[3],
            "dominantDriver": self.feature_names[dominant_idx],
        }

    def _is_within_healthy_nominal_bounds(self, feature_vector: list) -> bool:
        """
        Returns True when all 4 normalized features [cpu, ram, latency_slo, error_rate]
        are simultaneously within healthy nominal operating bounds. Prevents two-sided
        Isolation Forest from flagging fast/idle healthy services as lower-tail anomalies.
        """
        vec = np.asarray(feature_vector, dtype=float)
        if vec.shape != (4,):
            return False
        return bool(np.all(vec <= self.nominal_healthy_bounds))

    # Predicts runtime anomalies after enforcing schema version match, strict 4D input validation,
    # missing-telemetry protection (never masking missing data as 0), and 90s startup suppression.
    # Uses the promoted Causal Baseline-Calibrated 30s-Rolling model when causal_feature_vector
    # is supplied by the live streaming pipeline, with canonical 4D fallback for direct API calls.
    def predict(
        self,
        feature_vector: Union[Sequence[Any], Dict[str, Any]],
        pod_uptime_sec: float = 120.0,
        record_for_training: bool = True,
        feature_names: Optional[Sequence[str]] = None,
        schema_version: Optional[str] = None,
        missing_features: Optional[Sequence[str]] = None,
        causal_feature_vector: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        # Step 0A: Validate training/inference schema version & feature order compatibility
        ok, schema_err = validate_schema_compatibility(
            schema_version,
            feature_names,
            expected_schema_version=self.schema_version,
            expected_features=self.schema_features,
        )
        if not ok:
            raise ValueError(schema_err)

        # Step 0B: Missing telemetry guard — NEVER fill missing metrics with 0.0 to hide an anomaly
        if missing_features:
            missing_list = [str(m) for m in missing_features]
            return {
                "is_anomaly": False,
                "anomaly_score": None,
                "decision_function_score": None,
                "status": "INCOMPLETE_TELEMETRY",
                "inference_mode": "skipped_incomplete",
                "input_valid": False,
                "missing_features": missing_list,
                "prefiltered": False,
                "schema_version": self.schema_version,
                "reason": (
                    f"Incomplete telemetry (missing: {', '.join(missing_list)}). "
                    "Skipped ML inference instead of zero-filling to avoid hiding anomalies."
                ),
                "feature_attributions": None,
                "trained_samples_count": max(self.trained_samples_count, len(self.real_training_samples)),
                "model_source": self.model_source,
            }

        # Step 0C: Strict 4D Model Input Validation (presence, order, finite, ratio bounds)
        validated_vec = validate_feature_vector(
            feature_vector,
            feature_names=feature_names,
            expected_features=self.schema_features,
        )

        use_causal_promoted = (
            self.causal_rolling_model is not None and causal_feature_vector is not None
        )
        if use_causal_promoted:
            validated_causal = validate_feature_vector(
                causal_feature_vector,
                expected_features=self.causal_feature_names,
            )
            X_causal = np.array(validated_causal, dtype=float).reshape(1, -1)
            decision_score = float(self.causal_rolling_model.decision_function(X_causal)[0])
            raw_pred_is_outlier = bool(self.causal_rolling_model.predict(X_causal)[0] == -1)
            # Also catch severe HTTP 5xx request error surges from canonical feature[3]
            if validated_vec[3] >= 0.10:
                raw_pred_is_outlier = True
                decision_score = min(decision_score, -float(validated_vec[3]))
            attributions = self.compute_feature_attributions(
                validated_causal,
                decision_score,
                model_override=self.causal_rolling_model,
                medians_override=self.causal_baseline_medians,
            )
            inference_mode = "causal_rolling_promoted"
        else:
            X = np.array(validated_vec, dtype=float).reshape(1, -1)
            decision_score = float(self.model.decision_function(X)[0])
            raw_pred_is_outlier = bool(self.model.predict(X)[0] == -1)
            attributions = self.compute_feature_attributions(validated_vec, decision_score)
            inference_mode = "canonical_4d"

        # Step 1: Pre-filter check (Cao & Long 90s rule)
        if self.prefilter.is_in_startup_window(pod_uptime_sec):
            if raw_pred_is_outlier:
                self.raw_outlier_count += 1
                self.suppressed_startup_outlier_count += 1
            live_fpr_reduction = (
                round(
                    (self.suppressed_startup_outlier_count / self.raw_outlier_count) * 100.0,
                    2,
                )
                if self.raw_outlier_count > 0
                else 0.0
            )
            return {
                "is_anomaly": False,
                "anomaly_score": 0.0,
                "decision_function_score": 0.0,
                "status": "PREFILTERED_STARTUP",
                "inference_mode": inference_mode,
                "input_valid": True,
                "missing_features": [],
                "prefiltered": True,
                "schema_version": self.schema_version,
                "reason": f"Pod in startup window ({pod_uptime_sec}s < 90s)",
                "feature_attributions": attributions,
                "false_positive_reduction_percent": live_fpr_reduction,
                "trained_samples_count": len(self.real_training_samples),
            }

        # Step 2: One-sided degradation guard (suppress lower-tail false positives on healthy/idle services)
        if self._is_within_healthy_nominal_bounds(validated_vec):
            if record_for_training:
                self.record_real_telemetry_sample(
                    validated_vec, pod_uptime_sec, schema_version=self.schema_version
                )
            return {
                "is_anomaly": False,
                "anomaly_score": 0.0,
                "decision_function_score": round(max(0.0, decision_score), 4),
                "status": "NOMINAL",
                "inference_mode": inference_mode,
                "input_valid": True,
                "missing_features": [],
                "prefiltered": False,
                "schema_version": self.schema_version,
                "reason": "Nominal Operating Bounds (All normalized metrics within healthy SLO/limit band)",
                "feature_attributions": attributions,
                "trained_samples_count": max(self.trained_samples_count, len(self.real_training_samples)),
                "model_source": self.model_source,
            }

        if raw_pred_is_outlier:
            self.raw_outlier_count += 1

        # Feed only clean, non-anomalous post-warmup observations into online training buffer
        # so severe runtime spikes never poison the learned normal baseline
        if record_for_training and not raw_pred_is_outlier:
            self.record_real_telemetry_sample(
                validated_vec, pod_uptime_sec, schema_version=self.schema_version
            )

        # Step 3: Isolation Forest Inference
        raw_anomaly_score = max(0.0, 0.25 - (decision_score * 3.5))
        norm_anomaly_score = min(1.0, float(raw_anomaly_score))

        return {
            "is_anomaly": raw_pred_is_outlier,
            "anomaly_score": round(norm_anomaly_score, 3),
            "decision_function_score": round(decision_score, 4),
            "status": "ANOMALY" if raw_pred_is_outlier else "NORMAL",
            "inference_mode": inference_mode,
            "input_valid": True,
            "missing_features": [],
            "prefiltered": False,
            "schema_version": self.schema_version,
            "reason": f"Isolation Forest Evaluation ({inference_mode} · Primary Driver: {attributions['dominantDriver']})",
            "feature_attributions": attributions,
            "trained_samples_count": max(self.trained_samples_count, len(self.real_training_samples)),
            "model_source": self.model_source,
        }

    # Computes Precision, Recall, and False-Positive Reduction by testing model predictions
    # and startup suppression efficiency against labeled ground-truth benchmark datasets.
    def benchmark_performance(
        self,
        ground_truth_dataset: pd.DataFrame,
        progress_callback=None,
        batch_size: int = 5000,
        feature_cols: Optional[Sequence[str]] = None,
        canonical_guard_cols: Optional[Sequence[str]] = None,
    ) -> Dict[str, float]:
        """
        Evaluates Precision, Recall, and False-Positive Reduction against ground truth annotations.
        Uses vectorized batch inference for mathematically identical results at ~1000x speed.
        When evaluating non-canonical feature sets (e.g., causal relative features where index 3 is
        tail_amp_norm rather than error_rate), pass canonical_guard_cols explicitly so the one-sided
        nominal_healthy_bounds ([0.35, 0.35, 0.35, 0.02]) are ONLY ever applied to canonical 4D features.
        """
        total_rows = len(ground_truth_dataset)
        if total_rows == 0:
            return {
                "precision": 1.0,
                "recall": 1.0,
                "false_positive_reduction_percent": 0.0,
            }

        model_cols = list(feature_cols) if feature_cols is not None else [
            "cpu_norm",
            "memory_norm",
            "latency_norm",
            "error_rate",
        ]
        X_all = ground_truth_dataset[model_cols].to_numpy(dtype=float)

        # Apply canonical nominal_healthy_bounds ONLY to canonical 4D features, never to causal tail_amp_norm
        if canonical_guard_cols is not None and set(canonical_guard_cols).issubset(ground_truth_dataset.columns):
            X_guard_all: Optional[np.ndarray] = ground_truth_dataset[list(canonical_guard_cols)].to_numpy(dtype=float)
        elif feature_cols is None:
            X_guard_all = X_all
        else:
            X_guard_all = None

        if "pod_uptime_sec" in ground_truth_dataset.columns:
            uptimes_all = (
                ground_truth_dataset["pod_uptime_sec"]
                .fillna(120.0)
                .to_numpy(dtype=float)
            )
        else:
            uptimes_all = np.full(total_rows, 120.0, dtype=float)
        actual_all = ground_truth_dataset["is_anomaly"].to_numpy(dtype=bool)

        tp, fp, fn = 0, 0, 0
        raw_fp = 0  # False positives without 90s pre-filter

        for start in range(0, total_rows, max(1, batch_size)):
            end = min(start + max(1, batch_size), total_rows)
            X_batch = X_all[start:end]
            uptimes_batch = uptimes_all[start:end]
            actual_batch = actual_all[start:end]

            raw_pred = self.model.predict(X_batch) == -1
            in_startup = uptimes_batch < self.prefilter.startup_window_sec
            if X_guard_all is not None:
                healthy_nominal = np.all(
                    X_guard_all[start:end] <= self.nominal_healthy_bounds, axis=1
                )
            else:
                healthy_nominal = np.zeros(len(X_batch), dtype=bool)
            pred = raw_pred & (~in_startup) & (~healthy_nominal)

            self.raw_outlier_count += int(np.sum(raw_pred))
            self.suppressed_startup_outlier_count += int(np.sum(raw_pred & in_startup))

            raw_fp += int(np.sum(raw_pred & (~actual_batch)))
            tp += int(np.sum(pred & actual_batch))
            fp += int(np.sum(pred & (~actual_batch)))
            fn += int(np.sum((~pred) & actual_batch))

            if progress_callback is not None:
                progress_callback(end, total_rows)

        precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
        if raw_fp > 0:
            fpr_reduction = ((raw_fp - fp) / raw_fp) * 100.0
        elif self.raw_outlier_count > 0:
            fpr_reduction = (
                self.suppressed_startup_outlier_count / self.raw_outlier_count
            ) * 100.0
        else:
            fpr_reduction = 0.0

        return {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "false_positive_reduction_percent": round(fpr_reduction, 2),
        }
