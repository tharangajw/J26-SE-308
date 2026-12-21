"""The Brain: loads the XGBoost model and turns 10 features into a C-Score (0-100)."""
import warnings
import joblib
import numpy as np

warnings.filterwarnings("ignore", category=UserWarning)

from app.core.config import (MODEL_PATH, SCALER_PATH, MODEL_FEATURES,
                        FEATURE_NAMES, THRESHOLD)

# Pickles are version-sensitive: see the pinned versions in requirements.txt
# (must match the Colab training environment).
_model = joblib.load(MODEL_PATH)
_scaler = joblib.load(SCALER_PATH)


def _scale(row: list) -> np.ndarray:
    return _scaler.transform(np.array([row], dtype=float))


def predict_cscore(features: dict) -> dict:
    """features: dict with the 10 feature names (missing ones default to 0)."""
    row = [float(features.get(name, 0) or 0) for name in FEATURE_NAMES]

    # Model inputs: derived features are computed exactly as in training
    f = dict(zip(FEATURE_NAMES, row))
    f["coupling_index"] = f["commit_freq"] * f["co_deploy_rate"]
    f["blast_radius"] = f["api_changes"] * f["downstream_count"]
    model_row = [f[name] for name in MODEL_FEATURES]
    probability = float(_model.predict_proba(_scale(model_row))[0][1])  # prob. of high risk
    
    # --- Hybrid Governance: Phase 1 Soft Advisory vs Phase 2 Hard Guardrail ---
    # Phase 1 Coupling Index (> 0.50) acts as an architectural advisory warning;
    # the XGBoost model evaluates coupling in context with all 10 features without forced abort.
    c_freq = features.get("commit_freq", 0)
    c_deploy = features.get("co_deploy_rate", 0)
    coupling_index = round(0.5 * min(c_freq / 24, 1.0) + 0.5 * c_deploy, 3)
    coupling_warning = coupling_index > 0.5
        
    # --- Hard Guardrail: Phase 2 Blast Radius Constraint ---
    # Breaking API changes affecting downstream consumer services must abort immediately
    api_changes = features.get("api_changes", 0) or 0
    downstream_count = features.get("downstream_count", 0) or 0
    blast_radius = api_changes * downstream_count
    if blast_radius > 0:
        probability = max(probability, 0.98)  # Force C-Score to 98.0

    # --- Dynamic Risk Synthesis: Phase 3 Canary Runtime Telemetry ---
    # Scales continuously with observed runtime severity when any SLO boundary is breached,
    # blended with the XGBoost model probability (no fixed/hardcoded score).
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
        dynamic_risk = 0.30 + 0.66 * min(weighted_severity * 1.4, 1.0) + (0.25 * probability)
        probability = max(probability, min(0.96, dynamic_risk))
    # --------------------------------------------------------------------------

    cscore = round(probability * 100, 2)
    high_risk = cscore > THRESHOLD
    return {
        "cscore": cscore,
        "threshold": THRESHOLD,
        "decision": "HIGH_RISK" if high_risk else "LOW_RISK",
        "coupling_warning": coupling_warning,
        "features": dict(zip(FEATURE_NAMES, row)),
    }
