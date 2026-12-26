"""The Brain: loads the XGBoost model and turns 10 features into a C-Score (0-100)."""
from typing import Optional
import warnings
import joblib
import numpy as np
import pandas as pd
import xgboost as xgb

warnings.filterwarnings("ignore", category=UserWarning)

from app.core import config
from app.core.config import (MODEL_PATH, SCALER_PATH, MODEL_FEATURES,
                        FEATURE_NAMES, THRESHOLD, compute_advisory_coupling_index)

# Pickles are version-sensitive: see the pinned versions in requirements.txt
# (must match the Colab training environment).
_model = joblib.load(MODEL_PATH)
_scaler = joblib.load(SCALER_PATH)


def _scale(row: list) -> np.ndarray:
    df = pd.DataFrame([row], columns=MODEL_FEATURES, dtype=float)
    return _scaler.transform(df)


def _compute_contributions(scaled_row: np.ndarray) -> tuple[dict[str, float], Optional[float]]:
    """Compute per-feature log-odds (margin) SHAP contributions and bias from XGBoost."""
    try:
        dmat = xgb.DMatrix(scaled_row, feature_names=MODEL_FEATURES)
        contribs = _model.get_booster().predict(dmat, pred_contribs=True)[0]
        feat_contribs = {name: round(float(val), 4) for name, val in zip(MODEL_FEATURES, contribs[:-1])}
        bias = round(float(contribs[-1]), 4)
        return feat_contribs, bias
    except Exception:
        return {}, None


def predict_cscore(features: dict) -> dict:
    """features: dict with the 10 raw feature names (missing ones default to 0)."""
    row = [float(features.get(name, 0) or 0) for name in FEATURE_NAMES]

    # Model inputs: derived features are computed exactly as in the trained artifact:
    # - Model 'coupling_index' = commit_freq * co_deploy_rate (unbounded interaction, scaler max=25.306)
    # - Model 'blast_radius'   = api_changes * downstream_count
    # Note: cpu_spike_pct and mem_spike_pct are NOT in MODEL_FEATURES; they govern Phase 3 SLO checks below.
    f = dict(zip(FEATURE_NAMES, row))
    f["coupling_index"] = f["commit_freq"] * f["co_deploy_rate"]
    f["blast_radius"] = f["api_changes"] * f["downstream_count"]
    model_row = [f[name] for name in MODEL_FEATURES]
    scaled = _scale(model_row)
    ml_probability = float(_model.predict_proba(scaled)[0][1])  # raw ML prob. of high risk
    ml_cscore = round(ml_probability * 100, 2)
    ml_decision = "HIGH_RISK" if ml_cscore > THRESHOLD else "LOW_RISK"
    contributions, margin_bias = _compute_contributions(scaled)

    probability = ml_probability
    governance_overrides: list[str] = []

    # --- Hybrid Governance: Phase 1 Soft Advisory vs Phase 2 Hard Guardrail ---
    # Normalized Phase 1 Coupling Index (> 0.50) acts as an architectural advisory warning.
    c_freq = f["commit_freq"]
    c_deploy = f["co_deploy_rate"]
    coupling_index = compute_advisory_coupling_index(c_freq, c_deploy)
    coupling_warning = coupling_index > 0.5

    # --- Hard Guardrail: Phase 2 Blast Radius Constraint ---
    # Breaking API changes affecting downstream consumer services must abort immediately
    blast_radius = f["blast_radius"]
    if blast_radius > 0:
        probability = max(probability, 0.98)  # Force C-Score >= 98.0
        governance_overrides.append("phase2_blast_radius_guardrail")

    # --- Dynamic Risk Synthesis: Phase 3 Canary Runtime Telemetry ---
    # Scales continuously with observed runtime severity when any SLO boundary is breached,
    # blended with the XGBoost model probability (includes cpu_spike_pct and mem_spike_pct).
    slo_breached = (
        f["pod_restarts"] >= 2
        or f["error_rate_pct"] > 5.0
        or f["max_call_depth"] > 3
        or f["sync_call_count"] > 4
        or f.get("cpu_spike_pct", 0) >= 90.0
        or f.get("mem_spike_pct", 0) >= 90.0
    )
    if slo_breached:
        restart_sev = min(f["pod_restarts"] / 5.0, 1.0)
        error_sev = min(f["error_rate_pct"] / 100.0, 1.0)
        depth_sev = min(max(f["max_call_depth"] - 2.0, 0.0) / 6.0, 1.0)
        sync_sev = min(max(f["sync_call_count"] - 2.0, 0.0) / 12.0, 1.0)
        cpu_sev = min(max(f.get("cpu_spike_pct", 0) - 50.0, 0.0) / 50.0, 1.0)
        mem_sev = min(max(f.get("mem_spike_pct", 0) - 50.0, 0.0) / 50.0, 1.0)
        resource_sev = max(cpu_sev, mem_sev)

        weighted_severity = (
            0.35 * restart_sev
            + 0.30 * error_sev
            + 0.15 * depth_sev
            + 0.10 * sync_sev
            + 0.10 * resource_sev
        )
        dynamic_risk = 0.30 + 0.66 * min(weighted_severity * 1.4, 1.0) + (0.25 * ml_probability)
        if dynamic_risk > probability:
            governance_overrides.append("phase3_slo_breach_synthesis")
        probability = max(probability, min(0.96, dynamic_risk))
    # --------------------------------------------------------------------------

    cscore = round(probability * 100, 2)
    high_risk = cscore > THRESHOLD
    out = {
        "cscore": cscore,
        "ml_cscore": ml_cscore,
        "threshold": THRESHOLD,
        "decision": "HIGH_RISK" if high_risk else "LOW_RISK",
        "ml_decision": ml_decision,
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
