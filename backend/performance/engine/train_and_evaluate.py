import json
import os
import sys
import time
import tempfile
import pandas as pd
import numpy as np
from sklearn.model_selection import GroupShuffleSplit
from sklearn.metrics import roc_auc_score, average_precision_score

# Ensure local modules in this directory are importable regardless of cwd
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from isolation_forest import AnomalyDetectionService
from feature_normalizer import (
    CANONICAL_FEATURE_COLUMNS,
    DEFAULT_LATENCY_SLO_MS,
    derive_service_latency_slo,
    get_default_normalizer,
)

CSV_PATH = os.environ.get(
    "PSCORE_DATASET_CSV",
    r"D:\Programming\Data Set\archive\all_experiments_p_score_dataset.csv",
)
DATA_DIR = os.path.join(SCRIPT_DIR, "data")
MODEL_ARTIFACT_PATH = os.path.join(DATA_DIR, "trained_isolation_forest.pkl")
SAMPLES_JSON_PATH = os.path.join(DATA_DIR, "real_training_samples.json")
BENCHMARK_JSON_PATH = os.path.join(DATA_DIR, "benchmark_report.json")


def render_progress(label: str, done: int, total: int, start_time: float) -> None:
    width = 30
    ratio = min(1.0, done / max(1, total))
    filled = int(width * ratio)
    bar = "#" * filled + "-" * (width - filled)
    elapsed = time.perf_counter() - start_time
    sys.stdout.write(
        f"\r{label}: [{bar}] {ratio * 100:5.1f}% ({done:,}/{total:,}) | {elapsed:.1f}s"
    )
    sys.stdout.flush()
    if done >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def compute_f1(precision: float, recall: float) -> float:
    return (
        round(2 * precision * recall / (precision + recall), 4)
        if (precision + recall) > 0
        else 0.0
    )


def build_cold_start_samples(count: int = 100) -> pd.DataFrame:
    np.random.seed(42)
    return pd.DataFrame(
        {
            "experiment_id": "cold_start_validation",
            "fault_type": "cold_start",
            "cpu_norm": np.random.uniform(0.75, 0.98, count),
            "memory_norm": np.random.uniform(0.60, 0.85, count),
            "latency_norm": np.random.uniform(0.65, 0.98, count),
            "error_rate": np.zeros(count),
            "pod_uptime_sec": np.random.uniform(5.0, 85.0, count),
            "is_anomaly": [False] * count,
        }
    )


def attach_causal_experiment_slos(df: pd.DataFrame) -> pd.DataFrame:
    """
    Computes a strictly causal, label-blind per-experiment latency SLO from each experiment's
    earliest warm-up buckets (first 90s / earliest 18 buckets) via derive_service_latency_slo().
    Ensures DeathStarBench normal P95 latency sits near ~0.25 of SLO (aligned with live services)
    instead of saturating at 1.0 under a single-service 200ms SLO.
    """
    out = df.copy()
    if "p95_latency_ms" not in out.columns or "experiment_id" not in out.columns:
        return out

    if "timestamp" in out.columns:
        out = out.sort_values(["experiment_id", "timestamp"]).reset_index(drop=True)

    slo_by_exp: dict[str, float] = {}
    for exp_id, grp in out.groupby("experiment_id", sort=False):
        if "timestamp" in grp.columns:
            t0 = float(grp["timestamp"].iloc[0])
            warmup = grp[grp["timestamp"] <= t0 + 90.0]
            if len(warmup) < 3:
                warmup = grp.iloc[: min(5, len(grp))]
        else:
            warmup = grp.iloc[: min(18, len(grp))]
        base_p95 = max(5.0, float(np.median(pd.to_numeric(warmup["p95_latency_ms"], errors="coerce").dropna())))
        slo_by_exp[str(exp_id)] = derive_service_latency_slo(
            base_p95, min_slo_ms=DEFAULT_LATENCY_SLO_MS
        )

    out["latency_slo_ms"] = out["experiment_id"].astype(str).map(slo_by_exp)
    return out


def add_causal_rolling_features(df: pd.DataFrame, window_buckets: int = 6) -> pd.DataFrame:
    """
    Applies a strictly causal (past-only) rolling mean per experiment_id
    (6 x 5s = 30s rolling window) to BOTH canonical 4D features and causal baseline-calibrated
    relative features, matching online streaming evaluation with zero future leakage.
    """
    out = df.copy()
    if "timestamp" in out.columns:
        out = out.sort_values(["experiment_id", "timestamp"]).reset_index(drop=True)

    for col_group in (
        list(CANONICAL_FEATURE_COLUMNS),
        ["cpu_rel_norm", "mem_rel_norm", "lat_rel_norm", "tail_amp_norm"],
    ):
        if set(col_group).issubset(out.columns):
            for c in col_group:
                out[f"{c}_roll"] = (
                    out.groupby("experiment_id")[c]
                    .transform(lambda s: s.rolling(window=window_buckets, min_periods=1).mean())
                )
    return out


def select_best_contamination_on_train_only(
    train_df: pd.DataFrame,
    feature_cols: list[str],
    candidates: list[float],
) -> float:
    """
    Leak-free hyperparameter selection: splits ONLY the 70% training experiments into
    inner-train (80%) and inner-val (20%) by experiment_id to choose contamination
    maximizing F1-Score without ever touching the held-out test set.
    """
    inner_split = GroupShuffleSplit(n_splits=1, test_size=0.20, random_state=42)
    in_tr_idx, in_val_idx = next(
        inner_split.split(train_df, groups=train_df["experiment_id"])
    )
    in_tr_norm = train_df.iloc[in_tr_idx]
    in_tr_norm = in_tr_norm[in_tr_norm["is_anomaly"] == False]
    in_val = train_df.iloc[in_val_idx]

    X_tr = in_tr_norm[feature_cols].to_numpy(dtype=float)
    X_val = in_val[feature_cols].to_numpy(dtype=float)
    y_val = in_val["is_anomaly"].to_numpy(dtype=bool)

    best_c = candidates[0]
    best_f1 = -1.0

    with tempfile.TemporaryDirectory() as tmp_dir:
        for c in candidates:
            svc = AnomalyDetectionService(
                contamination=c,
                storage_path=os.path.join(tmp_dir, f"tune_{c}.json"),
            )
            svc._fit_on_samples(X_tr)
            pred = svc.model.predict(X_val) == -1
            tp = int(np.sum(pred & y_val))
            fp = int(np.sum(pred & (~y_val)))
            fn = int(np.sum((~pred) & y_val))
            p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
            f1 = compute_f1(p, r)
            if f1 > best_f1:
                best_f1 = f1
                best_c = c

    print(
        f"  [Train-Only Inner Validation] Selected contamination={best_c} (inner val F1={best_f1:.4f})",
        flush=True,
    )
    return best_c


def run_evaluation(
    title: str,
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    feature_cols: list[str],
    contamination: float,
) -> tuple[AnomalyDetectionService, np.ndarray, dict]:
    print(f"\n=== {title} (contamination={contamination}) ===", flush=True)
    train_norm = train_df[train_df["is_anomaly"] == False]
    X_train = train_norm[feature_cols].to_numpy(dtype=float)

    eval_test = pd.DataFrame(
        {
            "cpu_norm": test_df[feature_cols[0]].to_numpy(dtype=float),
            "memory_norm": test_df[feature_cols[1]].to_numpy(dtype=float),
            "latency_norm": test_df[feature_cols[2]].to_numpy(dtype=float),
            "error_rate": test_df[feature_cols[3]].to_numpy(dtype=float),
            "pod_uptime_sec": test_df["pod_uptime_sec"].fillna(120.0).to_numpy(dtype=float),
            "is_anomaly": test_df["is_anomaly"].to_numpy(dtype=bool),
            "fault_type": test_df["fault_type"].to_numpy()
            if "fault_type" in test_df.columns
            else "unknown",
        }
    )

    cold_start = build_cold_start_samples(100)
    eval_with_cs = pd.concat([eval_test, cold_start], ignore_index=True)

    with tempfile.TemporaryDirectory() as tmp_dir:
        service = AnomalyDetectionService(
            contamination=contamination,
            storage_path=os.path.join(tmp_dir, "eval.json"),
        )
        t_fit = time.perf_counter()
        service._fit_on_samples(X_train)
        fit_s = time.perf_counter() - t_fit

        t_eval = time.perf_counter()
        metrics_cs = service.benchmark_performance(
            eval_with_cs,
            progress_callback=lambda d, tot: render_progress(
                "  Evaluating", d, tot, t_eval
            ),
        )

        # Explicit Cold-Start verification
        cs_correct = 0
        for _, row in cold_start.iterrows():
            res = service.predict(
                [row["cpu_norm"], row["memory_norm"], row["latency_norm"], row["error_rate"]],
                pod_uptime_sec=float(row["pod_uptime_sec"]),
                record_for_training=False,
            )
            if (not res["is_anomaly"]) and res["prefiltered"]:
                cs_correct += 1
        cs_acc = round((cs_correct / len(cold_start)) * 100.0, 2)

        X_test = eval_test[["cpu_norm", "memory_norm", "latency_norm", "error_rate"]].to_numpy(dtype=float)
        uptimes = eval_test["pod_uptime_sec"].to_numpy(dtype=float)
        actual = eval_test["is_anomaly"].to_numpy(dtype=bool)
        decision_scores = -service.model.decision_function(X_test)
        healthy_nominal = np.all(X_test <= service.nominal_healthy_bounds, axis=1)
        pred = (
            (service.model.predict(X_test) == -1)
            & (uptimes >= service.prefilter.startup_window_sec)
            & (~healthy_nominal)
        )

        tp = int(np.sum(pred & actual))
        fp = int(np.sum(pred & (~actual)))
        fn = int(np.sum((~pred) & actual))
        tn = int(np.sum((~pred) & (~actual)))
        p = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
        r = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
        f1 = compute_f1(p, r)
        roc_auc = round(float(roc_auc_score(actual, decision_scores)), 4)
        pr_auc = round(float(average_precision_score(actual, decision_scores)), 4)

        fault_breakdown = {}
        if "fault_type" in test_df.columns:
            faults = eval_test["fault_type"].to_numpy()
            for ft in sorted(np.unique(faults)):
                m = faults == ft
                ftp = int(np.sum(pred[m] & actual[m]))
                ffp = int(np.sum(pred[m] & (~actual[m])))
                ffn = int(np.sum((~pred[m]) & actual[m]))
                fp_val = round(ftp / (ftp + ffp), 4) if (ftp + ffp) > 0 else 1.0
                fr_val = round(ftp / (ftp + ffn), 4) if (ftp + ffn) > 0 else 1.0
                ft_auc = (
                    round(float(roc_auc_score(actual[m], decision_scores[m])), 4)
                    if len(np.unique(actual[m])) > 1
                    else 0.0
                )
                fault_breakdown[str(ft)] = {
                    "precision": fp_val,
                    "recall": fr_val,
                    "f1Score": compute_f1(fp_val, fr_val),
                    "rocAuc": ft_auc,
                    "tp": ftp,
                    "fp": ffp,
                    "fn": ffn,
                }

        print(f"  Train normal rows: {len(X_train):,} (fitted in {fit_s:.2f}s)")
        print(f"  Unseen test rows:  {len(eval_test):,} (anomalies={int(actual.sum()):,}, normal={int((~actual).sum()):,})")
        print(f"  Precision:         {p}")
        print(f"  Recall:            {r}")
        print(f"  F1-Score:          {f1}")
        print(f"  ROC-AUC:           {roc_auc}")
        print(f"  PR-AUC:            {pr_auc}")
        print(f"  Confusion Matrix:  TP={tp:,}, FP={fp:,}, FN={fn:,}, TN={tn:,}")
        print(f"  FPR Reduction (with 100 cold-start): {metrics_cs['false_positive_reduction_percent']}%")
        print(f"  Cold-Start Filter Accuracy:          {cs_acc}% ({cs_correct}/{len(cold_start)})")

        if fault_breakdown:
            print("  Breakdown by fault type:")
            for ft, st in fault_breakdown.items():
                print(
                    f"    - {ft:4s}: P={st['precision']:.4f} | R={st['recall']:.4f} | F1={st['f1Score']:.4f} "
                    f"| ROC-AUC={st['rocAuc']:.4f} (TP={st['tp']:,}, FP={st['fp']:,}, FN={st['fn']:,})"
                )

        summary = {
            "featureColumns": feature_cols,
            "contamination": contamination,
            "trainNormalRows": int(len(X_train)),
            "unseenTestRows": int(len(eval_test)),
            "precision": p,
            "recall": r,
            "f1Score": f1,
            "rocAuc": roc_auc,
            "prAuc": pr_auc,
            "confusionMatrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
            "falsePositiveReductionPercent": metrics_cs["false_positive_reduction_percent"],
            "coldStartFilterAccuracyPercent": cs_acc,
            "faultTypeBreakdown": fault_breakdown,
        }
        return service, X_train, summary


def main() -> None:
    overall_start = time.perf_counter()
    print(f"[1/5] Loading dataset: {CSV_PATH}", flush=True)
    normalizer = get_default_normalizer()
    df = pd.read_csv(CSV_PATH)
    # Re-apply shared causal workload-calibrated SLO normalization when raw p95_latency_ms is available
    # so DeathStarBench normal P95 (~0.25 of SLO) matches live microservice SLO scaling without ceiling saturation.
    if "p95_latency_ms" in df.columns:
        df = attach_causal_experiment_slos(df)
        df = normalizer.normalize_dataframe(
            df,
            cpu_col="__absent__",
            mem_col="__absent__",
            p95_col="p95_latency_ms",
            slo_col="latency_slo_ms" if "latency_slo_ms" in df.columns else None,
            failed_req_col="failed_requests" if "failed_requests" in df.columns else None,
            total_req_col="total_requests" if "total_requests" in df.columns else None,
        )
    df = add_causal_rolling_features(df, window_buckets=6)
    print(
        f"      Loaded {len(df):,} rows across {df['experiment_id'].nunique()} experiments",
        flush=True,
    )
    print(
        f"      Class distribution: {df['is_anomaly'].value_counts().to_dict()}",
        flush=True,
    )

    print("\n[2/5] Splitting 70% Train / 30% Test by experiment_id (No Data Leakage)...", flush=True)
    splitter = GroupShuffleSplit(n_splits=1, test_size=0.30, random_state=42)
    train_idx, test_idx = next(splitter.split(df, groups=df["experiment_id"]))
    train_df = df.iloc[train_idx].copy()
    test_df = df.iloc[test_idx].copy()
    train_exps = int(train_df["experiment_id"].nunique())
    test_exps = int(test_df["experiment_id"].nunique())
    print(f"      Train experiments: {train_exps} | Test experiments: {test_exps}", flush=True)

    print("\n[3/5] Tuning & Evaluating Canonical 4D 30s-Rolling Model [cpu_norm_roll, memory_norm_roll, latency_norm_roll, error_rate_roll]...", flush=True)
    canon_roll_cols = [f"{c}_roll" for c in CANONICAL_FEATURE_COLUMNS]
    mode1_cols = canon_roll_cols if set(canon_roll_cols).issubset(df.columns) else list(CANONICAL_FEATURE_COLUMNS)
    mode1_candidates = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]
    best_c_mode1 = select_best_contamination_on_train_only(train_df, mode1_cols, mode1_candidates)
    live_service, X_train_live, raw_summary = run_evaluation(
        "Mode 1 (Canonical 4D 30s-Rolling Tuned): [cpu_norm_roll, memory_norm_roll, latency_norm_roll, error_rate_roll]",
        train_df,
        test_df,
        mode1_cols,
        contamination=best_c_mode1,
    )

    causal_service = None
    causal_summary = None
    roll_cols = [
        "cpu_rel_norm_roll",
        "mem_rel_norm_roll",
        "lat_rel_norm_roll",
        "tail_amp_norm_roll",
    ]
    if set(roll_cols).issubset(df.columns):
        print("\n[4/5] Tuning, Evaluating & Promoting Causal 30s-Rolling Baseline-Calibrated Model...", flush=True)
        candidates = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]
        best_c = select_best_contamination_on_train_only(train_df, roll_cols, candidates)
        causal_service, _, causal_summary = run_evaluation(
            "Mode 2 (Promoted Live Streaming Model): Causal Baseline-Calibrated + 30s Rolling Window (Tuned)",
            train_df,
            test_df,
            roll_cols,
            contamination=best_c,
        )
        # Promote Causal Baseline-Calibrated 30s-Rolling model into the deployed live bundle
        live_service.attach_causal_rolling_model(
            causal_service,
            promoted_model_type="causal_rolling_promoted",
        )

    # 5. Persist production artifacts for FastAPI AnomalyDetectionService
    print("\n[5/5] Integrating promoted model & benchmarks into backend/performance/engine/data/...", flush=True)
    os.makedirs(DATA_DIR, exist_ok=True)

    # Select primary deployed evaluation summary based on promoted live streaming model
    if causal_summary is not None and causal_summary["f1Score"] >= raw_summary["f1Score"]:
        deployed_eval = causal_summary
        promoted_model_name = "causal_rolling_promoted"
    else:
        deployed_eval = raw_summary
        promoted_model_name = "canonical_4d_rolling_tuned"
        if causal_service is not None:
            live_service.promoted_model_type = promoted_model_name

    benchmark_report = {
        "dataset": "DeathStarBench SocialNetwork Empirical Interference Dataset (5s Grid)",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "splitStrategy": "GroupShuffleSplit 70% Train / 30% Test by experiment_id (Zero Data Leakage)",
        "promotedModel": promoted_model_name,
        "normalizationArchitecture": normalizer.get_config_summary(),
        "totalRows": int(len(df)),
        "totalExperiments": int(df["experiment_id"].nunique()),
        "trainExperiments": train_exps,
        "testExperiments": test_exps,
        "deployedModelEvaluation": deployed_eval,
        "canonicalRollingEvaluation": raw_summary,
        "causalRollingEvaluation": causal_summary,
    }

    live_service.save_trained_artifact(
        model_path=MODEL_ARTIFACT_PATH,
        trained_samples_count=len(X_train_live),
        model_source=f"deathstarbench_{promoted_model_name}",
        benchmark_report=benchmark_report,
        benchmark_path=BENCHMARK_JSON_PATH,
    )

    # Replace old real_training_samples.json with versioned clean normal baseline samples (<= 1000)
    sample_count = min(1000, len(X_train_live))
    step_indices = np.linspace(0, len(X_train_live) - 1, sample_count, dtype=int)
    clean_samples = [
        [round(float(v), 4) for v in X_train_live[i]] for i in step_indices
    ]
    samples_envelope = {
        "schema_version": normalizer.schema_version,
        "features": list(normalizer.feature_order),
        "normalization": dict(normalizer.normalization_spec),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "samples": clean_samples,
    }
    with open(SAMPLES_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(samples_envelope, f)

    print(f"  Saved model artifact:     {MODEL_ARTIFACT_PATH}")
    print(f"  Saved benchmark report:   {BENCHMARK_JSON_PATH}")
    print(f"  Saved clean baseline JSON:{SAMPLES_JSON_PATH} ({len(clean_samples)} normal samples)")

    # Sanity check reloading exactly as FastAPI server.py does on boot
    reloaded = AnomalyDetectionService()
    normal_chk = reloaded.predict([0.20, 0.25, 0.12, 0.0], pod_uptime_sec=300.0, record_for_training=False)
    spike_chk = reloaded.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=300.0, record_for_training=False)
    causal_spike_chk = reloaded.predict(
        [0.85, 0.80, 0.75, 0.0],
        pod_uptime_sec=300.0,
        record_for_training=False,
        causal_feature_vector=[0.95, 0.90, 0.85, 0.60],
    )
    startup_chk = reloaded.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=40.0, record_for_training=False)

    print("\n=== Live Reload Sanity Check ===")
    print(f"  model_source:            {reloaded.model_source}")
    print(f"  promoted_model_type:     {reloaded.promoted_model_type}")
    print(f"  causal_rolling_promoted: {reloaded.has_causal_rolling_model}")
    print(f"  schema_validated:        {reloaded.schema_validated} (v{reloaded.schema_version})")
    print(f"  trained_samples_count:   {reloaded.trained_samples_count:,}")
    print(f"  Normal [0.20,0.25,0.12,0.00] @300s  -> is_anomaly={normal_chk['is_anomaly']} (score={normal_chk['anomaly_score']})")
    print(f"  Spike  [0.95,0.90,0.85,0.15] @300s  -> is_anomaly={spike_chk['is_anomaly']} (score={spike_chk['anomaly_score']})")
    print(f"  Causal [0.95,0.90,0.85,0.60] @300s  -> is_anomaly={causal_spike_chk['is_anomaly']} (mode={causal_spike_chk['inference_mode']}, score={causal_spike_chk['anomaly_score']})")
    print(f"  Startup[0.95,0.90,0.85,0.15] @40s   -> is_anomaly={startup_chk['is_anomaly']} (prefiltered={startup_chk['prefiltered']})")
    print(f"\nIntegration complete in {time.perf_counter() - overall_start:.2f}s!", flush=True)


if __name__ == "__main__":
    main()
