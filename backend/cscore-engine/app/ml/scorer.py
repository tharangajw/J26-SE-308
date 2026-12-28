"""The Brain: loads the validated Logistic Regression Pipeline and turns 10 features into a C-Score (0-100)."""
import math
from typing import Any, Optional
import warnings

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore", category=UserWarning)

from app.core import config
from app.core.config import (
    FEATURE_NAMES,
    MODEL_FEATURES,
    MODEL_PATH,
    THRESHOLD,
    compute_advisory_coupling_index,
)


def _load_and_validate_production_model(model_path: str) -> Pipeline:
    """Load the Logistic Regression sklearn Pipeline and verify its structure & feature contract."""
    model = joblib.load(model_path)
    if not isinstance(model, Pipeline):
        raise TypeError(f"Expected sklearn Pipeline at {model_path}, got {type(model).__name__}")
    steps = [step for _, step in model.steps]
    if not any(isinstance(s, StandardScaler) for s in steps) or not any(isinstance(s, LogisticRegression) for s in steps):
        raise TypeError("Production Pipeline must contain StandardScaler and LogisticRegression.")
    feat_in = getattr(model, "feature_names_in_", None)
    if feat_in is None or [str(f) for f in list(feat_in)] != list(MODEL_FEATURES):
        raise ValueError(
            f"Production model feature contract mismatch: expected {list(MODEL_FEATURES)}, "
            f"got {list(feat_in) if feat_in is not None else None}"
        )
    return model


_model: Pipeline = _load_and_validate_production_model(MODEL_PATH)


def _coerce_finite_float(val: Any, name: str, *, allow_none: bool = False) -> float:
    """Convert raw feature value to a finite float (rejecting None/bool/NaN/Inf for required features)."""
    if val is None:
        if allow_none:
            return 0.0
        raise ValueError(f"Missing required value for feature '{name}'")
    if isinstance(val, bool):
        raise ValueError(f"Invalid boolean value for feature '{name}'")
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Non-numeric value for feature '{name}': {val!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"Non-finite value for feature '{name}': {val!r}")
    return num


def _compute_contributions(raw_row: list[float]) -> tuple[dict[str, float], Optional[float]]:
    """Compute exact per-feature log-odds (margin) contributions from StandardScaler + LogisticRegression."""
    try:
        scaler = next(s for _, s in _model.steps if isinstance(s, StandardScaler))
        clf = next(s for _, s in _model.steps if isinstance(s, LogisticRegression))
        x = np.asarray(raw_row, dtype=float)
        z = (x - scaler.mean_) / scaler.scale_
        contribs = clf.coef_[0] * z
        feat_contribs = {name: round(float(val), 4) for name, val in zip(MODEL_FEATURES, contribs)}
        bias = round(float(clf.intercept_[0]), 4)
        return feat_contribs, bias
    except Exception:
        return {}, None


def predict_cscore(features: dict) -> dict:
    """Validate 10 raw features, run Logistic Regression Pipeline, and apply hybrid governance."""
    if not isinstance(features, dict):
        raise ValueError("features must be a dict")

    _OPTIONAL_REPORTING_FEATURES = frozenset({"cpu_spike_pct", "mem_spike_pct"})
    row = [
        _coerce_finite_float(
            features.get(name),
            name,
            allow_none=(name in _OPTIONAL_REPORTING_FEATURES),
        )
        for name in FEATURE_NAMES
    ]
    for derived_name in ("coupling_index", "blast_radius"):
        if derived_name in features:
            _coerce_finite_float(features[derived_name], derived_name, allow_none=False)

    # Derived interaction features computed identically to V2 training data:
    # - coupling_index = commit_freq * co_deploy_rate
    # - blast_radius   = api_changes * downstream_count
    # Note: cpu_spike_pct and mem_spike_pct are reporting-only Phase 3 telemetry (not in MODEL_FEATURES).
    f = dict(zip(FEATURE_NAMES, row))
    f["coupling_index"] = f["commit_freq"] * f["co_deploy_rate"]
    f["blast_radius"] = f["api_changes"] * f["downstream_count"]
    model_row = [f[name] for name in MODEL_FEATURES]

    if len(model_row) != len(MODEL_FEATURES) or not all(math.isfinite(v) for v in model_row):
        raise ValueError("Invalid or non-finite values in MODEL_FEATURES vector.")

    feat_in = getattr(_model, "feature_names_in_", None)
    if feat_in is not None and [str(c) for c in list(feat_in)] != list(MODEL_FEATURES):
        raise ValueError("Production model feature_names_in_ does not match MODEL_FEATURES.")

    # Pass raw, unscaled features directly to the Pipeline (StandardScaler runs inside _model exactly once)
    raw_df = pd.DataFrame([model_row], columns=MODEL_FEATURES, dtype=float)
    ml_probability = float(_model.predict_proba(raw_df)[0][1])
    ml_cscore = round(ml_probability * 100.0, 2)
    threshold = float(config.THRESHOLD)
    ml_decision = "HIGH_RISK" if ml_cscore > threshold else "LOW_RISK"
    contributions, margin_bias = _compute_contributions(model_row)

    probability = ml_probability
    governance_overrides: list[str] = []

    # --- Hybrid Governance: Phase 1 Soft Advisory vs Phase 2 Hard Guardrail ---
    c_freq = f["commit_freq"]
    c_deploy = f["co_deploy_rate"]
    coupling_index = compute_advisory_coupling_index(c_freq, c_deploy)
    coupling_warning = coupling_index > 0.5

    # --- Hard Guardrail: Phase 2 Blast Radius Constraint ---
    blast_radius = f["blast_radius"]
    if blast_radius > 0:
        probability = max(probability, 0.98)
        governance_overrides.append("phase2_blast_radius_guardrail")

    # --- Dynamic Risk Synthesis: Phase 3 Canary Runtime Telemetry ---
    slo_breached = (
        f["pod_restarts"] >= 2
        or f["error_rate_pct"] > 5.0
        or f["max_call_depth"] > 3
        or f["sync_call_count"] > 4
    )
    if slo_breached:
        restart_sev = min(f["pod_restarts"] / 5.0, 1.0)
        error_sev = min(f["error_rate_pct"] / 100.0, 1.0)
        depth_sev = min(max(f["max_call_depth"] - 2.0, 0.0) / 6.0, 1.0)
        sync_sev = min(max(f["sync_call_count"] - 2.0, 0.0) / 12.0, 1.0)

        weighted_severity = (
            0.35 * restart_sev
            + 0.30 * error_sev
            + 0.15 * depth_sev
            + 0.10 * sync_sev
        )
        dynamic_risk = 0.42 + 0.54 * min(weighted_severity * 1.4, 1.0) + (0.25 * ml_probability)
        if dynamic_risk > probability:
            governance_overrides.append("phase3_slo_breach_synthesis")
        probability = max(probability, min(0.96, dynamic_risk))

    cscore = round(probability * 100.0, 2)
    high_risk = cscore > threshold
    out = {
        "cscore": cscore,
        "ml_cscore": ml_cscore,
        "threshold": threshold,
        "decision": "HIGH_RISK" if high_risk else "LOW_RISK",
        "ml_decision": ml_decision,
        "model_type": "logistic_regression",
        "governance_overrides": governance_overrides,
        "coupling_warning": coupling_warning,
        "advisory_coupling_index": coupling_index,
        "ml_coupling_index": round(f["coupling_index"], 4),
        "feature_contributions": contributions,
        "contribution_space": "log_odds_margin",
        "ml_margin_bias": margin_bias,
        "features": dict(zip(FEATURE_NAMES, row)),
    }
    if config.SHADOW_MODELS_ENABLED:
        try:
            from app.ml.shadow import predict_shadow_models
            out["shadow_predictions"] = predict_shadow_models(model_row)
        except Exception:
            pass
    return out
