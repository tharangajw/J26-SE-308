"""Strict Shadow Mode predictor for candidate research ML models.

- Disabled by default (`CSCORE_SHADOW_MODELS_ENABLED=false`).
- Lazy-loads candidate artifacts only when enabled and invoked.
- Passes raw, unscaled `MODEL_FEATURES` (never applies production `MinMaxScaler`).
- Uses each candidate's calibrated threshold from `metadata.json` (`0.405`, `0.425`, `0.360`).
- Isolates load/inference errors per model so production scoring is never affected.
"""
import json
import math
import os
import threading
from typing import Any, Optional

import joblib
import pandas as pd
import xgboost as xgb

from app.core import config
from app.core.config import MODEL_FEATURES

AUDITED_CANDIDATE_THRESHOLDS = {
    "Logistic Regression": 0.405,
    "Random Forest": 0.425,
    "XGBoost": 0.360,
}

_CANDIDATE_SPECS = (
    ("logistic_regression", "Logistic Regression", "logistic_regression.joblib", "joblib"),
    ("random_forest", "Random Forest", "random_forest.joblib", "joblib"),
    ("xgboost", "XGBoost", "xgboost_model.json", "xgb_json"),
)

_LOCK = threading.Lock()
_LOADED_MODELS: dict[str, Any] = {}
_LOADED_THRESHOLDS: Optional[dict[str, float]] = None
_LOADED_DIR: Optional[str] = None


def reset_shadow_cache():
    """Clear cached shadow models and thresholds (for testing/reconfiguration)."""
    global _LOADED_THRESHOLDS, _LOADED_DIR
    with _LOCK:
        _LOADED_MODELS.clear()
        _LOADED_THRESHOLDS = None
        _LOADED_DIR = None


def _load_thresholds(model_dir: str) -> dict[str, float]:
    """Load and validate candidate thresholds from metadata.json against audited values."""
    meta_path = os.path.join(model_dir, "metadata.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    raw_thresholds = meta.get("thresholds") or {}
    validated: dict[str, float] = {}
    for meta_key, expected_val in AUDITED_CANDIDATE_THRESHOLDS.items():
        if meta_key not in raw_thresholds:
            raise ValueError(f"Missing threshold for '{meta_key}' in metadata.json")
        actual = float(raw_thresholds[meta_key])
        if not math.isclose(actual, expected_val, abs_tol=1e-6):
            raise ValueError(
                f"Threshold mismatch for '{meta_key}': expected {expected_val}, got {actual}"
            )
        validated[meta_key] = actual
    return validated


def _load_single_candidate(key: str, filename: str, loader_kind: str, model_dir: str) -> Any:
    path = os.path.join(model_dir, filename)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Candidate artifact not found: {path}")
    if loader_kind == "xgb_json":
        model = xgb.XGBClassifier()
        model.load_model(path)
        return model
    return joblib.load(path)


def _verify_candidate_features(model: Any) -> Optional[str]:
    """Verify candidate model's feature_names_in_ matches MODEL_FEATURES order when available."""
    feat_in = getattr(model, "feature_names_in_", None)
    if feat_in is not None:
        actual = [str(f) for f in list(feat_in)]
        if actual != list(MODEL_FEATURES):
            return f"Feature contract mismatch: expected {list(MODEL_FEATURES)}, got {actual}"
    return None


def predict_shadow_models(raw_model_row: list[float]) -> dict[str, dict[str, Any]]:
    """Run all candidate models on raw, unscaled `MODEL_FEATURES` with per-model isolation."""
    global _LOADED_THRESHOLDS, _LOADED_DIR
    model_dir = config.SHADOW_MODEL_DIR
    raw_df = pd.DataFrame([raw_model_row], columns=MODEL_FEATURES, dtype=float)

    with _LOCK:
        if _LOADED_DIR != model_dir:
            _LOADED_MODELS.clear()
            _LOADED_THRESHOLDS = None
            _LOADED_DIR = model_dir
        if _LOADED_THRESHOLDS is None:
            try:
                _LOADED_THRESHOLDS = _load_thresholds(model_dir)
            except Exception as exc:
                return {
                    key: {"status": "error", "error": f"metadata.json error: {exc}"}
                    for key, _, _, _ in _CANDIDATE_SPECS
                }
        thresholds = dict(_LOADED_THRESHOLDS)

    results: dict[str, dict[str, Any]] = {}
    for key, meta_key, filename, loader_kind in _CANDIDATE_SPECS:
        try:
            with _LOCK:
                model = _LOADED_MODELS.get(key)
                if model is None:
                    model = _load_single_candidate(key, filename, loader_kind, model_dir)
                    _LOADED_MODELS[key] = model

            incompat_reason = _verify_candidate_features(model)
            if incompat_reason:
                results[key] = {"status": "incompatible", "error": incompat_reason}
                continue

            prob = float(model.predict_proba(raw_df)[0][1])
            thresh = thresholds[meta_key]
            results[key] = {
                "status": "ok",
                "probability": round(prob, 6),
                "cscore": round(prob * 100.0, 2),
                "threshold": round(thresh * 100.0, 2),
                "decision": "HIGH_RISK" if prob >= thresh else "LOW_RISK",
            }
        except Exception as exc:
            results[key] = {
                "status": "error",
                "error": str(exc),
            }
    return results
