"""Tests for Strict Shadow Mode candidate ML models."""
import json
import os
import shutil

import joblib
import pandas as pd

from app.core import config
from app.core.config import MODEL_FEATURES
from app.ml import scorer, shadow


def _sample_features():
    return {
        "commit_freq": 8.0,
        "co_deploy_rate": 0.5,
        "api_changes": 0.0,
        "downstream_count": 2.0,
        "max_call_depth": 3.0,
        "sync_call_count": 2.0,
        "cpu_spike_pct": 40.0,
        "mem_spike_pct": 45.0,
        "error_rate_pct": 1.0,
        "pod_restarts": 0.0,
    }


def test_shadow_disabled_by_default_and_never_loads_or_runs(monkeypatch):
    shadow.reset_shadow_cache()
    assert config.SHADOW_MODELS_ENABLED is False
    monkeypatch.setattr(shadow, "_load_single_candidate", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Should not load!")))

    res = scorer.predict_cscore(_sample_features())
    assert "shadow_predictions" not in res
    assert shadow._LOADED_MODELS == {}


def test_production_output_identical_and_raw_features_passed(monkeypatch):
    shadow.reset_shadow_cache()
    feats = _sample_features()

    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", False)
    prod_off = scorer.predict_cscore(feats)

    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", True)
    prod_on = scorer.predict_cscore(feats)

    shadow_preds = prod_on.pop("shadow_predictions")
    assert prod_on == prod_off

    # Verify all 3 candidates ran and used their own metadata thresholds (not 28.9)
    assert set(shadow_preds.keys()) == {"logistic_regression", "random_forest", "xgboost"}
    assert shadow_preds["logistic_regression"]["threshold"] == 40.5
    assert shadow_preds["random_forest"]["threshold"] == 42.5
    assert shadow_preds["xgboost"]["threshold"] == 36.0
    for key in ("logistic_regression", "random_forest", "xgboost"):
        assert shadow_preds[key]["status"] == "ok"
        assert 0.0 <= shadow_preds[key]["cscore"] <= 100.0


def test_candidate_models_receive_raw_unscaled_baseline_rows(monkeypatch):
    shadow.reset_shadow_cache()
    split_path = os.path.join(config.SHADOW_MODEL_DIR, "train_test_split.joblib")
    split = joblib.load(split_path)
    x_test: pd.DataFrame = split["X_test"]
    row_df = x_test.iloc[[0]]
    row_dict = row_df.iloc[0].to_dict()

    # Run via shadow module directly on raw row
    raw_row = [float(row_dict[c]) for c in MODEL_FEATURES]
    captured_dfs = []

    orig_lr = shadow._load_single_candidate("logistic_regression", "logistic_regression.joblib", "joblib", config.SHADOW_MODEL_DIR)
    orig_predict = orig_lr.predict_proba

    def spy_predict(df):
        captured_dfs.append(df.copy())
        return orig_predict(df)

    monkeypatch.setattr(orig_lr, "predict_proba", spy_predict)
    shadow._LOADED_DIR = config.SHADOW_MODEL_DIR
    shadow._LOADED_MODELS["logistic_regression"] = orig_lr

    res = shadow.predict_shadow_models(raw_row)
    assert len(captured_dfs) == 1
    assert list(captured_dfs[0].columns) == MODEL_FEATURES
    assert captured_dfs[0].iloc[0].tolist() == raw_row  # Raw unscaled, NOT MinMaxScaler
    assert res["logistic_regression"]["status"] == "ok"


def test_lazy_loading_and_per_model_threshold_decisions(monkeypatch):
    shadow.reset_shadow_cache()
    assert shadow._LOADED_MODELS == {}

    class FakeModel:
        def __init__(self, prob: float):
            self.prob = prob
        def predict_proba(self, df):
            return [[1.0 - self.prob, self.prob]]

    # 38.0% prob: above XGBoost (36.0) -> HIGH_RISK, below LR (40.5) & RF (42.5) -> LOW_RISK
    # (Whereas production threshold 28.9 would have marked all 3 HIGH_RISK!)
    monkeypatch.setattr(
        shadow, "_load_single_candidate",
        lambda key, *a: FakeModel(0.38),
    )
    res = shadow.predict_shadow_models([1.0] * 10)
    assert res["xgboost"]["decision"] == "HIGH_RISK"
    assert res["logistic_regression"]["decision"] == "LOW_RISK"
    assert res["random_forest"]["decision"] == "LOW_RISK"


def test_missing_or_corrupted_candidate_does_not_affect_others_or_production(monkeypatch, tmp_path):
    shadow.reset_shadow_cache()
    bad_dir = tmp_path / "models_partial"
    bad_dir.mkdir()
    shutil.copy(os.path.join(config.SHADOW_MODEL_DIR, "metadata.json"), bad_dir / "metadata.json")
    shutil.copy(os.path.join(config.SHADOW_MODEL_DIR, "logistic_regression.joblib"), bad_dir / "logistic_regression.joblib")
    (bad_dir / "random_forest.joblib").write_bytes(b"corrupted-pickle-data")
    # xgboost_model.json intentionally missing

    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", True)
    monkeypatch.setattr(config, "SHADOW_MODEL_DIR", str(bad_dir))

    res = scorer.predict_cscore(_sample_features())
    assert res["decision"] in ("LOW_RISK", "HIGH_RISK")
    assert res["cscore"] is not None
    sp = res["shadow_predictions"]
    assert sp["logistic_regression"]["status"] == "ok"
    assert sp["random_forest"]["status"] == "error"
    assert sp["xgboost"]["status"] == "error"


def test_incompatible_candidate_features_and_github_report_section(monkeypatch):
    from app.github.checks import build_report

    shadow.reset_shadow_cache()

    class WrongFeatureModel:
        feature_names_in_ = ["commit_freq", "wrong_feature"]
        def predict_proba(self, df):
            raise AssertionError("Should not run predict_proba on incompatible model")

    monkeypatch.setattr(shadow, "_load_single_candidate", lambda key, *a: WrongFeatureModel())
    res = shadow.predict_shadow_models([1.0] * 10)
    for k in ("logistic_regression", "random_forest", "xgboost"):
        assert res[k]["status"] == "incompatible"
        assert "Feature contract mismatch" in res[k]["error"]

    shadow.reset_shadow_cache()
    monkeypatch.setattr(config, "SHADOW_MODELS_ENABLED", True)
    prod = scorer.predict_cscore(_sample_features())
    report = build_report(
        "orders-service",
        prod,
        {"coupling_index": 0.25},
        {"blast_radius": 0, "api_changes": 0, "downstream_count": 2, "downstream_services": ["gateway"], "breaking_messages": []},
    )
    assert "### Research Model Comparison (Non-Authoritative)" in report
    assert "`logistic_regression`" in report
    assert "`random_forest`" in report
    assert "`xgboost`" in report
