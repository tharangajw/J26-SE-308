"""Standalone Offline ML-Only vs Hybrid Governance Ablation Study.

Evaluates the three locked research models across four governance modes:
  A: ML-only predictions
  B: ML + Phase 2 blast-radius hard guardrail
  C: ML + Phase 2 + Phase 3 SLO synthesis
  D: Full hybrid governance (Phase 1 soft advisory + Phase 2 + Phase 3)

Uses exact governance formulas from `app/ml/scorer.py` without modifying
any production code, model artifacts, or thresholds.
"""
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    matthews_corrcoef,
    precision_score,
    recall_score,
    roc_auc_score,
)

BASE_DIR = Path(__file__).resolve().parent
FEATURES = [
    "commit_freq",
    "co_deploy_rate",
    "coupling_index",
    "api_changes",
    "downstream_count",
    "blast_radius",
    "max_call_depth",
    "sync_call_count",
    "error_rate_pct",
    "pod_restarts",
]
LOCKED_THRESHOLDS = {
    "Logistic Regression": 0.405,
    "Random Forest": 0.425,
    "Research XGBoost": 0.360,
}


def apply_governance(df: pd.DataFrame, ml_probs: np.ndarray, mode: str) -> dict:
    """Apply exact Phase 1/2/3 governance rules from app/ml/scorer.py."""
    probs = ml_probs.copy().astype(float)
    n = len(df)
    p2_overrides = np.zeros(n, dtype=bool)
    p3_overrides = np.zeros(n, dtype=bool)
    p1_advisory = np.zeros(n, dtype=bool)

    c_freq = df["commit_freq"].to_numpy(dtype=float)
    c_deploy = df["co_deploy_rate"].to_numpy(dtype=float)
    blast = df["blast_radius"].to_numpy(dtype=float)
    restarts = df["pod_restarts"].to_numpy(dtype=float)
    err_pct = df["error_rate_pct"].to_numpy(dtype=float)
    depth = df["max_call_depth"].to_numpy(dtype=float)
    sync_cnt = df["sync_call_count"].to_numpy(dtype=float)
    # Note: cpu_spike_pct and mem_spike_pct are absent from V2/V3 CSVs (default 0.0)
    cpu_pct = df["cpu_spike_pct"].to_numpy(dtype=float) if "cpu_spike_pct" in df.columns else np.zeros(n)
    mem_pct = df["mem_spike_pct"].to_numpy(dtype=float) if "mem_spike_pct" in df.columns else np.zeros(n)

    if mode in ("B", "C", "D"):
        mask_p2 = blast > 0
        p2_overrides = mask_p2 & (probs < 0.98)
        probs = np.where(mask_p2, np.maximum(probs, 0.98), probs)

    if mode in ("C", "D"):
        slo_breached = (
            (restarts >= 2)
            | (err_pct > 5.0)
            | (depth > 3)
            | (sync_cnt > 4)
            | (cpu_pct >= 90.0)
            | (mem_pct >= 90.0)
        )
        restart_sev = np.minimum(restarts / 5.0, 1.0)
        error_sev = np.minimum(err_pct / 100.0, 1.0)
        depth_sev = np.minimum(np.maximum(depth - 2.0, 0.0) / 6.0, 1.0)
        sync_sev = np.minimum(np.maximum(sync_cnt - 2.0, 0.0) / 12.0, 1.0)
        cpu_sev = np.minimum(np.maximum(cpu_pct - 50.0, 0.0) / 50.0, 1.0)
        mem_sev = np.minimum(np.maximum(mem_pct - 50.0, 0.0) / 50.0, 1.0)
        resource_sev = np.maximum(cpu_sev, mem_sev)
        weighted_sev = (
            0.35 * restart_sev
            + 0.30 * error_sev
            + 0.15 * depth_sev
            + 0.10 * sync_sev
            + 0.10 * resource_sev
        )
        dynamic_risk = 0.30 + 0.66 * np.minimum(weighted_sev * 1.4, 1.0) + (0.25 * ml_probs)
        capped_dynamic = np.minimum(0.96, dynamic_risk)
        p3_overrides = slo_breached & (capped_dynamic > probs)
        probs = np.where(slo_breached, np.maximum(probs, capped_dynamic), probs)

    if mode == "D":
        advisory_idx = 0.5 * np.minimum(c_freq / 24.0, 1.0) + 0.5 * c_deploy
        p1_advisory = np.round(advisory_idx, 3) > 0.5

    return {
        "final_probs": probs,
        "p2_override_count": int(p2_overrides.sum()),
        "p3_override_count": int(p3_overrides.sum()),
        "p1_advisory_count": int(p1_advisory.sum()),
    }


def compute_metrics(y_true: np.ndarray, probs: np.ndarray, thr: float) -> dict:
    preds = (probs > thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, preds).ravel()
    return {
        "Accuracy": round(float(accuracy_score(y_true, preds)), 4),
        "Precision": round(float(precision_score(y_true, preds, zero_division=0)), 4),
        "Recall": round(float(recall_score(y_true, preds, zero_division=0)), 4),
        "F1": round(float(f1_score(y_true, preds, zero_division=0)), 4),
        "ROC_AUC": round(float(roc_auc_score(y_true, probs)), 4),
        "PR_AUC": round(float(average_precision_score(y_true, probs)), 4),
        "MCC": round(float(matthews_corrcoef(y_true, preds)), 4),
        "Brier": round(float(brier_score_loss(y_true, probs)), 4),
        "FPR": round(float(fp / (fp + tn)) if (fp + tn) else 0.0, 4),
        "FNR": round(float(fn / (fn + tp)) if (fn + tp) else 0.0, 4),
        "TP": int(tp),
        "FP": int(fp),
        "FN": int(fn),
        "TN": int(tn),
    }


def scenario_breakdown(y_true: np.ndarray, probs: np.ndarray, thr: float, scenarios: np.ndarray) -> dict:
    preds = (probs > thr).astype(int)
    out = {}
    for sc in sorted(set(scenarios)):
        mask = scenarios == sc
        ys = y_true[mask]
        ps = preds[mask]
        pos = int(ys.sum())
        neg = int((1 - ys).sum())
        tp = int(((ys == 1) & (ps == 1)).sum())
        fp = int(((ys == 0) & (ps == 1)).sum())
        fn = int(((ys == 1) & (ps == 0)).sum())
        out[sc] = {
            "N": int(mask.sum()),
            "pos": pos,
            "neg": neg,
            "Recall": round(tp / pos, 4) if pos else None,
            "FPR": round(fp / neg, 4) if neg else None,
            "FN": fn,
            "FP": fp,
        }
    return out


def main():
    splits = joblib.load(BASE_DIR / "train_test_split.joblib")
    v2 = pd.read_csv(BASE_DIR / "dataset_v2.csv")
    v3 = pd.read_csv(BASE_DIR / "dataset_v3.csv")

    X_v2 = splits["X_test"][FEATURES]
    y_v2 = np.asarray(splits["y_test"])
    scen_v2 = v2.loc[splits["X_test"].index, "scenario_type"].to_numpy()

    X_v3 = v3[FEATURES]
    y_v3 = v3["deployment_failure"].to_numpy()
    scen_v3 = v3["scenario_type"].to_numpy()

    lr = joblib.load(BASE_DIR / "logistic_regression.joblib")
    rf = joblib.load(BASE_DIR / "random_forest.joblib")
    xm = xgb.XGBClassifier()
    xm.load_model(str(BASE_DIR / "xgboost_model.json"))

    models = [
        ("Logistic Regression", lr, LOCKED_THRESHOLDS["Logistic Regression"]),
        ("Random Forest", rf, LOCKED_THRESHOLDS["Random Forest"]),
        ("Research XGBoost", xm, LOCKED_THRESHOLDS["Research XGBoost"]),
    ]

    datasets = [
        ("V2_test", X_v2, y_v2, scen_v2),
        ("V3_shift", X_v3, y_v3, scen_v3),
    ]

    report = {}
    for dname, X, y, scens in datasets:
        report[dname] = {}
        print("=" * 90)
        print(f"DATASET: {dname} (N={len(y)}, pos={int(y.sum())}, neg={int((1 - y).sum())})")
        print("=" * 90)
        for mname, mdl, thr in models:
            ml_probs = mdl.predict_proba(X)[:, 1]
            report[dname][mname] = {}
            print(f"\n--- {mname} (locked threshold={thr}) ---")
            for mode in ("A", "B", "C", "D"):
                gov = apply_governance(X, ml_probs, mode)
                metrics = compute_metrics(y, gov["final_probs"], thr)
                sc_metrics = scenario_breakdown(y, gov["final_probs"], thr, scens)
                report[dname][mname][mode] = {
                    "metrics": metrics,
                    "overrides": {
                        "p2": gov["p2_override_count"],
                        "p3": gov["p3_override_count"],
                        "p1_advisory": gov["p1_advisory_count"],
                    },
                    "scenarios": sc_metrics,
                }
                print(
                    f"  Mode {mode}: Acc={metrics['Accuracy']:.4f} Prec={metrics['Precision']:.4f} "
                    f"Rec={metrics['Recall']:.4f} F1={metrics['F1']:.4f} "
                    f"ROC={metrics['ROC_AUC']:.4f} PR={metrics['PR_AUC']:.4f} "
                    f"MCC={metrics['MCC']:.4f} Brier={metrics['Brier']:.4f} "
                    f"FPR={metrics['FPR']:.4f} FNR={metrics['FNR']:.4f} "
                    f"(TP={metrics['TP']} FP={metrics['FP']} FN={metrics['FN']} TN={metrics['TN']}) "
                    f"[ovr: P2={gov['p2_override_count']}, P3={gov['p3_override_count']}, P1_adv={gov['p1_advisory_count']}]"
                )
            # Print scenario comparison A vs C for key insights
            print("  Scenario Recall / FPR (Mode A ML-Only -> Mode C ML+P2+P3):")
            for sc in sorted(set(scens)):
                sa = report[dname][mname]["A"]["scenarios"][sc]
                sc_ = report[dname][mname]["C"]["scenarios"][sc]
                print(
                    f"    {sc:22s} | Rec: {sa['Recall']:.4f} -> {sc_['Recall']:.4f} | "
                    f"FPR: {sa['FPR']:.4f} -> {sc_['FPR']:.4f} | FN: {sa['FN']} -> {sc_['FN']}"
                )


if __name__ == "__main__":
    main()
