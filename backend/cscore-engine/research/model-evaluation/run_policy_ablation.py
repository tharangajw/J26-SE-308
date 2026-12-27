"""Offline Evidence-Based Governance Policy Ablation (Research Only).

Compares:
  - ML-only baseline (with separate probability metrics: ROC-AUC, PR-AUC, Brier)
  - P0: Existing Hybrid Governance (exact app/ml/scorer.py rules)
  - P1: Critical Runtime Guardrails (pod_restarts >= 2 or error_rate_pct > 5.0)
  - P2: Multi-Signal Corroborated Guardrail
  - P3-Strict: Tiered Four-State Governance (ELEVATED_RISK requires approval, not auto-blocked)
  - P3-Conservative: Tiered Four-State Governance (ELEVATED_RISK treated as blocked)

Strictly read-only with respect to production code, models, datasets, and thresholds.
"""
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


def evaluate_policy_row(
    row: dict,
    ml_prob: float,
    thr: float,
    policy: str,
    evidence_complete: bool = True,
    execution_failed: bool = False,
    oom_killed: bool = False,
    confirmed_consumer_count: int = 0,
) -> dict:
    """Evaluate a single sample under a governance policy without using target labels.

    Returns dict with: ml_pred, state, blocked (0/1), advisory_coupling, elevated_indicators.
    """
    ml_pred = int(ml_prob > thr)

    if not evidence_complete:
        return {
            "ml_pred": ml_pred,
            "state": "INCOMPLETE",
            "blocked": 1,  # Fail-closed
            "advisory_coupling": False,
            "elevated_indicators": ["incomplete_evidence"],
        }

    c_freq = float(row.get("commit_freq", 0.0) or 0.0)
    c_deploy = float(row.get("co_deploy_rate", 0.0) or 0.0)
    blast = float(row.get("blast_radius", 0.0) or 0.0)
    depth = float(row.get("max_call_depth", 0.0) or 0.0)
    sync_cnt = float(row.get("sync_call_count", 0.0) or 0.0)
    err_pct = float(row.get("error_rate_pct", 0.0) or 0.0)
    restarts = float(row.get("pod_restarts", 0.0) or 0.0)

    advisory_idx = round(0.5 * min(c_freq / 24.0, 1.0) + 0.5 * c_deploy, 3)
    advisory_coupling = advisory_idx > 0.5

    elevated_indicators = []
    if blast > 0:
        elevated_indicators.append("static_blast_radius")
    if depth > 3:
        elevated_indicators.append("max_call_depth_gt_3")
    if sync_cnt > 4:
        elevated_indicators.append("sync_call_count_gt_4")
    if advisory_coupling:
        elevated_indicators.append("advisory_coupling_gt_0.5")

    if policy == "ML_ONLY":
        state = "HIGH_RISK" if ml_pred else "LOW_RISK"
        return {
            "ml_pred": ml_pred,
            "state": state,
            "blocked": ml_pred,
            "advisory_coupling": advisory_coupling,
            "elevated_indicators": [],
        }

    if policy == "P0":
        prob = ml_prob
        if blast > 0:
            prob = max(prob, 0.98)
        slo_breached = restarts >= 2 or err_pct > 5.0 or depth > 3 or sync_cnt > 4
        if slo_breached:
            restart_sev = min(restarts / 5.0, 1.0)
            error_sev = min(err_pct / 100.0, 1.0)
            depth_sev = min(max(depth - 2.0, 0.0) / 6.0, 1.0)
            sync_sev = min(max(sync_cnt - 2.0, 0.0) / 12.0, 1.0)
            weighted = 0.35 * restart_sev + 0.30 * error_sev + 0.15 * depth_sev + 0.10 * sync_sev
            dyn = 0.30 + 0.66 * min(weighted * 1.4, 1.0) + (0.25 * ml_prob)
            prob = max(prob, min(0.96, dyn))
        blocked = int(prob > thr)
        return {
            "ml_pred": ml_pred,
            "state": "HIGH_RISK" if blocked else "LOW_RISK",
            "blocked": blocked,
            "advisory_coupling": advisory_coupling,
            "elevated_indicators": elevated_indicators,
        }

    runtime_alert = (restarts >= 2) or (err_pct > 5.0)
    confirmed_critical = execution_failed or oom_killed or (confirmed_consumer_count > 0)

    if policy == "P1":
        blocked = int(bool(ml_pred or confirmed_critical or runtime_alert))
        state = "HIGH_RISK" if blocked else ("ELEVATED_RISK" if elevated_indicators else "LOW_RISK")
        return {
            "ml_pred": ml_pred,
            "state": state,
            "blocked": blocked,
            "advisory_coupling": advisory_coupling,
            "elevated_indicators": elevated_indicators,
        }

    if policy == "P2":
        corroborated = (blast > 0) and (err_pct > 2.0 or depth > 3 or sync_cnt > 4)
        blocked = int(bool(ml_pred or confirmed_critical or runtime_alert or corroborated))
        state = "HIGH_RISK" if blocked else ("ELEVATED_RISK" if elevated_indicators else "LOW_RISK")
        return {
            "ml_pred": ml_pred,
            "state": state,
            "blocked": blocked,
            "advisory_coupling": advisory_coupling,
            "elevated_indicators": elevated_indicators,
        }

    if policy in ("P3_STRICT", "P3_CONSERVATIVE"):
        if ml_pred or confirmed_critical or runtime_alert:
            state = "HIGH_RISK"
        elif elevated_indicators:
            state = "ELEVATED_RISK"
        else:
            state = "LOW_RISK"
        blocked = int(state == "HIGH_RISK") if policy == "P3_STRICT" else int(state in ("HIGH_RISK", "ELEVATED_RISK"))
        return {
            "ml_pred": ml_pred,
            "state": state,
            "blocked": blocked,
            "advisory_coupling": advisory_coupling,
            "elevated_indicators": elevated_indicators,
        }

    raise ValueError(f"Unknown policy: {policy}")


def evaluate_policy_vectorized(df: pd.DataFrame, ml_probs: np.ndarray, thr: float, policy: str) -> dict:
    """Fast vectorized evaluation over DataFrame (10 MODEL_FEATURES only, no missing-value fabrication)."""
    ml_preds = (ml_probs > thr).astype(int)
    n = len(df)
    c_freq = df["commit_freq"].to_numpy(dtype=float)
    c_deploy = df["co_deploy_rate"].to_numpy(dtype=float)
    blast = df["blast_radius"].to_numpy(dtype=float)
    depth = df["max_call_depth"].to_numpy(dtype=float)
    sync_cnt = df["sync_call_count"].to_numpy(dtype=float)
    err_pct = df["error_rate_pct"].to_numpy(dtype=float)
    restarts = df["pod_restarts"].to_numpy(dtype=float)

    advisory_coupling = np.round(0.5 * np.minimum(c_freq / 24.0, 1.0) + 0.5 * c_deploy, 3) > 0.5
    elevated = (blast > 0) | (depth > 3) | (sync_cnt > 4) | advisory_coupling
    runtime_alert = (restarts >= 2) | (err_pct > 5.0)

    if policy == "ML_ONLY":
        blocked = ml_preds.copy()
        states = np.where(blocked == 1, "HIGH_RISK", "LOW_RISK")
    elif policy == "P0":
        probs = ml_probs.copy().astype(float)
        probs = np.where(blast > 0, np.maximum(probs, 0.98), probs)
        slo_breached = (restarts >= 2) | (err_pct > 5.0) | (depth > 3) | (sync_cnt > 4)
        weighted = (
            0.35 * np.minimum(restarts / 5.0, 1.0)
            + 0.30 * np.minimum(err_pct / 100.0, 1.0)
            + 0.15 * np.minimum(np.maximum(depth - 2.0, 0.0) / 6.0, 1.0)
            + 0.10 * np.minimum(np.maximum(sync_cnt - 2.0, 0.0) / 12.0, 1.0)
        )
        dyn = 0.30 + 0.66 * np.minimum(weighted * 1.4, 1.0) + (0.25 * ml_probs)
        probs = np.where(slo_breached, np.maximum(probs, np.minimum(0.96, dyn)), probs)
        blocked = (probs > thr).astype(int)
        states = np.where(blocked == 1, "HIGH_RISK", "LOW_RISK")
    elif policy == "P1":
        blocked = ((ml_preds == 1) | runtime_alert).astype(int)
        states = np.where(blocked == 1, "HIGH_RISK", np.where(elevated, "ELEVATED_RISK", "LOW_RISK"))
    elif policy == "P2":
        corroborated = (blast > 0) & ((err_pct > 2.0) | (depth > 3) | (sync_cnt > 4))
        blocked = ((ml_preds == 1) | runtime_alert | corroborated).astype(int)
        states = np.where(blocked == 1, "HIGH_RISK", np.where(elevated, "ELEVATED_RISK", "LOW_RISK"))
    elif policy in ("P3_STRICT", "P3_CONSERVATIVE"):
        high = (ml_preds == 1) | runtime_alert
        states = np.where(high, "HIGH_RISK", np.where(elevated, "ELEVATED_RISK", "LOW_RISK"))
        blocked = (states == "HIGH_RISK").astype(int) if policy == "P3_STRICT" else np.isin(states, ["HIGH_RISK", "ELEVATED_RISK"]).astype(int)
    else:
        raise ValueError(f"Unknown policy: {policy}")

    return {"ml_preds": ml_preds, "blocked": blocked, "states": states}


def summarize_metrics(y_true: np.ndarray, ml_preds: np.ndarray, blocked: np.ndarray, states: np.ndarray) -> dict:
    tn, fp, fn, tp = confusion_matrix(y_true, blocked).ravel()
    flips = (ml_preds == 0) & (blocked == 1)
    tp_flips = int((flips & (y_true == 1)).sum())
    fp_flips = int((flips & (y_true == 0)).sum())
    return {
        "Accuracy": round(float(accuracy_score(y_true, blocked)), 4),
        "Precision": round(float(precision_score(y_true, blocked, zero_division=0)), 4),
        "Recall": round(float(recall_score(y_true, blocked, zero_division=0)), 4),
        "F1": round(float(f1_score(y_true, blocked, zero_division=0)), 4),
        "MCC": round(float(matthews_corrcoef(y_true, blocked)), 4),
        "FPR": round(float(fp / (fp + tn)) if (fp + tn) else 0.0, 4),
        "FNR": round(float(fn / (fn + tp)) if (fn + tp) else 0.0, 4),
        "TP": int(tp),
        "FP": int(fp),
        "FN": int(fn),
        "TN": int(tn),
        "ML_to_Block_Flips": int(flips.sum()),
        "TP_Flips": tp_flips,
        "FP_Flips": fp_flips,
        "Count_LOW_RISK": int((states == "LOW_RISK").sum()),
        "Count_ELEVATED_RISK": int((states == "ELEVATED_RISK").sum()),
        "Count_HIGH_RISK": int((states == "HIGH_RISK").sum()),
        "Count_INCOMPLETE": int((states == "INCOMPLETE").sum()),
    }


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
    policies = ["ML_ONLY", "P0", "P1", "P2", "P3_STRICT", "P3_CONSERVATIVE"]
    datasets = [("V2_test", X_v2, y_v2, scen_v2), ("V3_shift", X_v3, y_v3, scen_v3)]

    summary_rows = []
    scenario_rows = []

    for dname, X, y, scens in datasets:
        print("=" * 95)
        print(f"DATASET: {dname} (N={len(y)}, pos={int(y.sum())}, neg={int((1 - y).sum())})")
        print("=" * 95)
        for mname, mdl, thr in models:
            ml_probs = mdl.predict_proba(X)[:, 1]
            ml_roc = round(float(roc_auc_score(y, ml_probs)), 4)
            ml_pr = round(float(average_precision_score(y, ml_probs)), 4)
            ml_brier = round(float(brier_score_loss(y, ml_probs)), 4)
            print(f"\n--- {mname} (thr={thr}) | ML-Only Prob Metrics: ROC-AUC={ml_roc}, PR-AUC={ml_pr}, Brier={ml_brier} ---")

            for pol in policies:
                res = evaluate_policy_vectorized(X, ml_probs, thr, pol)
                m = summarize_metrics(y, res["ml_preds"], res["blocked"], res["states"])
                summary_rows.append({"Dataset": dname, "Model": mname, "Threshold": thr, "Policy": pol, **m})
                print(
                    f"  {pol:16s} | Acc={m['Accuracy']:.4f} Prec={m['Precision']:.4f} Rec={m['Recall']:.4f} "
                    f"F1={m['F1']:.4f} MCC={m['MCC']:.4f} FPR={m['FPR']:.4f} FNR={m['FNR']:.4f} | "
                    f"Flips={m['ML_to_Block_Flips']} (TP={m['TP_Flips']}, FP={m['FP_Flips']}) | "
                    f"States[L={m['Count_LOW_RISK']}, E={m['Count_ELEVATED_RISK']}, H={m['Count_HIGH_RISK']}]"
                )
                for sc in sorted(set(scens)):
                    mask = scens == sc
                    ys = y[mask]
                    bs = res["blocked"][mask]
                    pos = int(ys.sum())
                    neg = int((1 - ys).sum())
                    tp_s = int(((ys == 1) & (bs == 1)).sum())
                    fp_s = int(((ys == 0) & (bs == 1)).sum())
                    fn_s = int(((ys == 1) & (bs == 0)).sum())
                    scenario_rows.append({
                        "Dataset": dname,
                        "Model": mname,
                        "Policy": pol,
                        "Scenario": sc,
                        "N": int(mask.sum()),
                        "Pos": pos,
                        "Neg": neg,
                        "Recall": round(tp_s / pos, 4) if pos else None,
                        "FPR": round(fp_s / neg, 4) if neg else None,
                        "FN": fn_s,
                        "FP": fp_s,
                    })

    pd.DataFrame(summary_rows).to_csv(BASE_DIR / "policy_ablation_results.csv", index=False)
    pd.DataFrame(scenario_rows).to_csv(BASE_DIR / "policy_ablation_scenarios.csv", index=False)
    print("\nSaved policy_ablation_results.csv and policy_ablation_scenarios.csv")


if __name__ == "__main__":
    main()
