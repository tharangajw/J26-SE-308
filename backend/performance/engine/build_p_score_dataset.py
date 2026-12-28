import os
import re
import sys
import json
import glob
import time
import numpy as np
import pandas as pd
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from feature_normalizer import (
    DEFAULT_LATENCY_SLO_MS,
    derive_service_latency_slo,
    normalize_cpu,
    normalize_error_rate,
    normalize_latency,
    normalize_memory,
)

RAW_DATASET_DIR = os.environ.get(
    "RAW_DATASET_DIR",
    r"D:\Programming\Data Set\archive\raw_dataset",
)
OUTPUT_CSV = os.environ.get(
    "PSCORE_DATASET_CSV",
    r"D:\Programming\Data Set\archive\all_experiments_p_score_dataset.csv",
)
GRID_SEC = 5.0
LATENCY_SLO_MS = float(os.environ.get("LATENCY_SLO_MS", str(DEFAULT_LATENCY_SLO_MS)))
CAUSAL_BASELINE_SEC = 90.0  # Initial warm-up baseline window (strictly past-only, label-blind)


def render_progress(label: str, done: int, total: int, start_time: float) -> None:
    width = 30
    ratio = min(1.0, done / max(1, total))
    filled = int(width * ratio)
    bar = "#" * filled + "-" * (width - filled)
    elapsed = time.perf_counter() - start_time
    sys.stdout.write(
        f"\r{label}: [{bar}] {ratio * 100:5.1f}% ({done}/{total}) | {elapsed:.1f}s"
    )
    sys.stdout.flush()
    if done >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def parse_all_phase_windows(exp_dir: str) -> list[tuple[float, float]]:
    """
    Parses exact interference ON intervals [(start_ts, end_ts), ...] across ALL `*_phases*` files
    (supports both `userv2_phases` and `memory_userv3_phases` naming formats).
    """
    windows: list[tuple[float, float]] = []
    for phase_file in glob.glob(os.path.join(exp_dir, "*_phases*")):
        with open(phase_file, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        starts = [float(x) for x in re.findall(r"starts at ([0-9.]+)", txt)]
        ends = [float(x) for x in re.findall(r"ends at ([0-9.]+)", txt)]
        for s, e in zip(starts, ends):
            if e > s:
                windows.append((s, e))
    return windows


def load_prom_series(prom_dir: str, pattern: str) -> tuple[np.ndarray, np.ndarray]:
    matches = glob.glob(os.path.join(prom_dir, pattern))
    if not matches:
        return np.array([]), np.array([])
    try:
        with open(matches[0], "r", encoding="utf-8", errors="ignore") as f:
            raw = json.load(f)
        if not raw:
            return np.array([]), np.array([])
        ts = np.array([float(x[0]) for x in raw], dtype=float)
        val = np.array([float(x[1]) for x in raw], dtype=float)
        order = np.argsort(ts)
        return ts[order], val[order]
    except Exception:
        return np.array([]), np.array([])


def interpolate_rate_on_grid(
    ts_arr: np.ndarray, val_arr: np.ndarray, grid_ts: np.ndarray
) -> np.ndarray:
    if len(ts_arr) < 2:
        return np.zeros(len(grid_ts), dtype=float)
    dt = np.diff(ts_arr)
    dv = np.diff(val_arr)
    valid = dt > 0
    if not np.any(valid):
        return np.zeros(len(grid_ts), dtype=float)
    rate_ts = ts_arr[1:][valid]
    rate_val = np.maximum(0.0, dv[valid] / dt[valid])
    return np.interp(grid_ts, rate_ts, rate_val, left=rate_val[0], right=rate_val[-1])


def interpolate_gauge_on_grid(
    ts_arr: np.ndarray, val_arr: np.ndarray, grid_ts: np.ndarray
) -> np.ndarray:
    if len(ts_arr) == 0:
        return np.zeros(len(grid_ts), dtype=float)
    return np.interp(grid_ts, ts_arr, val_arr, left=val_arr[0], right=val_arr[-1])


def parse_pod_limits(exp_dir: str) -> tuple[dict[str, dict], float | None]:
    pod_meta: dict[str, dict] = {}
    start_timestamps: list[float] = []

    for pod_file in glob.glob(os.path.join(exp_dir, "pods_describe", "*")):
        with open(pod_file, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()

        app_match = re.search(r"app-name=([^\s]+)", text)
        start_match = re.search(r"Start Time:\s+([^\n]+)", text)
        cpu_lim_match = re.search(r"Limits:[\s\S]*?cpu:\s+([^\s]+)", text)
        mem_lim_match = re.search(r"Limits:[\s\S]*?memory:\s+([^\s]+)", text)

        if not app_match:
            continue
        service_name = app_match.group(1).strip()

        if start_match:
            try:
                dt = datetime.strptime(
                    start_match.group(1).strip(), "%a, %d %b %Y %H:%M:%S %z"
                )
                start_timestamps.append(dt.timestamp())
            except ValueError:
                pass

        cpu_limit = 1.0
        if cpu_lim_match:
            c_str = cpu_lim_match.group(1).strip()
            try:
                cpu_limit = (
                    float(c_str[:-1]) / 1000.0
                    if c_str.endswith("m")
                    else float(c_str)
                )
            except ValueError:
                cpu_limit = 1.0

        mem_limit_bytes = 1024 * 1024 * 1024
        if mem_lim_match:
            m_str = mem_lim_match.group(1).strip()
            try:
                if m_str.endswith("Mi"):
                    mem_limit_bytes = float(m_str[:-2]) * 1024 * 1024
                elif m_str.endswith("Gi"):
                    mem_limit_bytes = float(m_str[:-2]) * 1024 * 1024 * 1024
            except ValueError:
                mem_limit_bytes = 1024 * 1024 * 1024

        pod_meta[service_name] = {
            "cpu_limit": max(0.05, cpu_limit),
            "mem_limit": max(1.0, mem_limit_bytes),
        }

    median_start = float(np.median(start_timestamps)) if start_timestamps else None
    return pod_meta, median_start


def main() -> None:
    start_time = time.perf_counter()
    exp_folders = sorted([f.path for f in os.scandir(RAW_DATASET_DIR) if f.is_dir()])
    print(
        f"Found {len(exp_folders)} experiment folders in {RAW_DATASET_DIR}",
        flush=True,
    )

    all_rows = []
    skipped = 0

    for exp_idx, exp_dir in enumerate(exp_folders, start=1):
        exp_name = os.path.basename(exp_dir)
        fault_type = exp_name.split("_")[0].lower()

        windows = parse_all_phase_windows(exp_dir)
        if not windows:
            skipped += 1
            render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)
            continue

        # 1. Load traces (critical_latency)
        trace_ts_list = []
        crit_lat_list = []

        for i in range(1, 6):
            cp_matches = glob.glob(
                os.path.join(exp_dir, "processed_traces", f"compose_critical_path_{i}*")
            )
            st_matches = glob.glob(
                os.path.join(exp_dir, "processed_traces", f"compose_rps_start_time_{i}*")
            )
            if not (cp_matches and st_matches):
                continue
            try:
                df_cp = pd.read_csv(cp_matches[0], usecols=["critical_latency"])
                df_st = pd.read_csv(st_matches[0])
            except Exception:
                continue
            n = min(len(df_cp), len(df_st))
            if n == 0:
                continue
            ts = pd.to_numeric(df_st.iloc[:n, 0], errors="coerce").to_numpy(dtype=float)
            c_lat = pd.to_numeric(df_cp["critical_latency"].iloc[:n], errors="coerce").to_numpy(dtype=float)
            valid = (~np.isnan(ts)) & (~np.isnan(c_lat))
            if not np.any(valid):
                continue
            ts = ts[valid]
            if ts[0] > 1e14:
                ts = ts / 1e6
            elif ts[0] > 1e11:
                ts = ts / 1e3
            trace_ts_list.append(ts)
            crit_lat_list.append(c_lat[valid] / 1000.0)  # ms

        if not trace_ts_list:
            skipped += 1
            render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)
            continue

        trace_ts = np.concatenate(trace_ts_list)
        crit_lat_ms = np.concatenate(crit_lat_list)
        order = np.argsort(trace_ts)
        trace_ts = trace_ts[order]
        crit_lat_ms = crit_lat_ms[order]

        # Build uniform 5-second grid covering the trace span
        t_min, t_max = float(trace_ts[0]), float(trace_ts[-1])
        if t_max - t_min < CAUSAL_BASELINE_SEC + GRID_SEC * 2:
            skipped += 1
            render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)
            continue

        grid_ts = np.arange(t_min + GRID_SEC, t_max, GRID_SEC)

        # 2. Load cluster Prometheus metrics aligned onto the 5-second grid
        pod_meta, median_start_ts = parse_pod_limits(exp_dir)
        prom_dir = os.path.join(exp_dir, "prom_metrics")

        cpu_matrix = []
        mem_matrix = []
        # Separate infrastructure diagnostic signals (NEVER mixed into HTTP request error_rate)
        diag_oom_rate = np.zeros(len(grid_ts), dtype=float)
        diag_packet_drops_rate = np.zeros(len(grid_ts), dtype=float)
        diag_net_recv_errors_rate = np.zeros(len(grid_ts), dtype=float)
        diag_mem_failures_rate = np.zeros(len(grid_ts), dtype=float)
        # Optional HTTP request error counters when present in Prometheus dumps
        failed_req_rate = np.zeros(len(grid_ts), dtype=float)
        total_req_rate = np.zeros(len(grid_ts), dtype=float)

        for service, meta in pod_meta.items():
            cpu_ts, cpu_val = load_prom_series(
                prom_dir, f"{service}_container_cpu_usage_seconds_total*"
            )
            mem_ts, mem_val = load_prom_series(
                prom_dir, f"{service}_container_memory_usage_bytes*"
            )
            if len(cpu_ts) >= 2:
                cpu_rate = interpolate_rate_on_grid(cpu_ts, cpu_val, grid_ts)
                cpu_matrix.append(
                    np.array(
                        [normalize_cpu(val, meta["cpu_limit"], decimals=5) for val in cpu_rate],
                        dtype=float,
                    )
                )
            if len(mem_ts) >= 1:
                mem_g = interpolate_gauge_on_grid(mem_ts, mem_val, grid_ts)
                mem_matrix.append(
                    np.array(
                        [normalize_memory(val, meta["mem_limit"], decimals=5) for val in mem_g],
                        dtype=float,
                    )
                )

            # Separate infrastructure diagnostic counters (kept out of request error_rate)
            for pat, target_arr in (
                (f"{service}_container_network_receive_errors_total*", diag_net_recv_errors_rate),
                (f"{service}_container_network_receive_packets_dropped_total*", diag_packet_drops_rate),
                (f"{service}_container_oom_events_total*", diag_oom_rate),
                (f"{service}_container_memory_failures_total*", diag_mem_failures_rate),
            ):
                ets, evals = load_prom_series(prom_dir, pat)
                if len(ets) >= 2:
                    target_arr += interpolate_rate_on_grid(ets, evals, grid_ts)

            # Request-based HTTP counters if present in experiment metrics
            req_tot_ts, req_tot_val = load_prom_series(prom_dir, f"{service}_http_requests_total*")
            if len(req_tot_ts) >= 2:
                total_req_rate += interpolate_rate_on_grid(req_tot_ts, req_tot_val, grid_ts)
            req_err_ts, req_err_val = load_prom_series(prom_dir, f"{service}_http_requests_5xx_total*")
            if len(req_err_ts) >= 2:
                failed_req_rate += interpolate_rate_on_grid(req_err_ts, req_err_val, grid_ts)

        if not cpu_matrix or not mem_matrix:
            skipped += 1
            render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)
            continue

        # Cluster-level resource saturation per 5s bucket (90th percentile across pods captures hot pods)
        cpu_grid = np.percentile(np.vstack(cpu_matrix), 90, axis=0)
        mem_grid = np.percentile(np.vstack(mem_matrix), 90, axis=0)
        err_grid = np.array(
            [
                normalize_error_rate(f_req, t_req, decimals=5)
                for f_req, t_req in zip(failed_req_rate, total_req_rate)
            ],
            dtype=float,
        )

        # 3. Trace latency stats per 5s window (sliding 15s window for smooth P95)
        p95_crit = np.full(len(grid_ts), np.nan, dtype=float)
        p50_crit = np.full(len(grid_ts), np.nan, dtype=float)

        left_idxs = np.searchsorted(trace_ts, grid_ts - 15.0, side="left")
        right_idxs = np.searchsorted(trace_ts, grid_ts, side="right")

        for i in range(len(grid_ts)):
            l, r = int(left_idxs[i]), int(right_idxs[i])
            if r - l >= 5:
                p95_crit[i] = float(np.percentile(crit_lat_ms[l:r], 95))
                p50_crit[i] = float(np.median(crit_lat_ms[l:r]))

        valid_mask = ~np.isnan(p95_crit)
        if np.sum(valid_mask) < 10:
            skipped += 1
            render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)
            continue

        # 4. Causal initial warm-up baseline (first 90s ONLY - strictly past-only, label-blind!)
        base_mask = valid_mask & (grid_ts <= t_min + CAUSAL_BASELINE_SEC)
        if np.sum(base_mask) < 3:
            # Fallback to earliest 5 valid buckets (still strictly causal & label-blind)
            valid_indices = np.where(valid_mask)[0][:5]
            base_mask = np.zeros(len(grid_ts), dtype=bool)
            base_mask[valid_indices] = True

        base_cpu = max(0.02, float(np.median(cpu_grid[base_mask])))
        base_mem = max(0.02, float(np.median(mem_grid[base_mask])))
        base_p95 = max(5.0, float(np.median(p95_crit[base_mask])))
        base_p50 = max(5.0, float(np.median(p50_crit[base_mask])))
        # Causal workload-calibrated latency SLO: normal steady-state P95 lands around ~0.25 of SLO
        # (matching live single-service SLO scaling without saturating at 1.0)
        experiment_slo_ms = derive_service_latency_slo(base_p95, min_slo_ms=LATENCY_SLO_MS)

        # Exact ground-truth ON/OFF mask across all phase windows
        is_anom_arr = np.zeros(len(grid_ts), dtype=bool)
        for s_ts, e_ts in windows:
            is_anom_arr |= (grid_ts >= s_ts) & (grid_ts <= e_ts)

        # Skip the first 90s calibration period itself so evaluation only measures post-calibration
        eval_indices = np.where(valid_mask & (grid_ts > t_min + CAUSAL_BASELINE_SEC))[0]

        for i in eval_indices:
            t_curr = float(grid_ts[i])
            # Relative causal ratios mapped to [0, 1]: normal (~1.0x) -> ~0.15, 3x+ spike -> ~1.0
            cpu_ratio = float(cpu_grid[i]) / base_cpu
            mem_ratio = float(mem_grid[i]) / base_mem
            p95_ratio = float(p95_crit[i]) / base_p95
            p50_ratio = float(p50_crit[i]) / base_p50

            cpu_rel_norm = float(np.clip((cpu_ratio - 0.5) / 2.0, 0.0, 1.0))
            mem_rel_norm = float(np.clip((mem_ratio - 0.5) / 2.0, 0.0, 1.0))
            # Combine P50 & P95 relative shift for clean tail-latency sensitivity
            lat_rel_norm = float(
                np.clip(((0.5 * p50_ratio + 0.5 * p95_ratio) - 0.8) / 2.2, 0.0, 1.0)
            )
            tail_amp_norm = float(
                np.clip((float(p95_crit[i]) / max(1.0, float(p50_crit[i])) - 1.0) / 5.0, 0.0, 1.0)
            )

            pod_uptime_sec = (
                round(t_curr - median_start_ts, 2) if median_start_ts else 180.0
            )

            all_rows.append(
                {
                    "experiment_id": exp_name,
                    "fault_type": fault_type,
                    "timestamp": round(t_curr, 2),
                    # Canonical 4D normalized features via shared feature_normalizer (Single Source of Truth)
                    "cpu_norm": round(float(cpu_grid[i]), 5),
                    "memory_norm": round(float(mem_grid[i]), 5),
                    "p95_latency_ms": round(float(p95_crit[i]), 3),
                    "p50_latency_ms": round(float(p50_crit[i]), 3),
                    "latency_slo_ms": round(float(experiment_slo_ms), 2),
                    "latency_norm": normalize_latency(float(p95_crit[i]), experiment_slo_ms, decimals=5),
                    "error_rate": round(float(err_grid[i]), 5),
                    # Separate infrastructure diagnostic signals (not mixed into request error_rate)
                    "diag_oom_events_rate": round(float(diag_oom_rate[i]), 5),
                    "diag_packet_drops_rate": round(float(diag_packet_drops_rate[i]), 5),
                    "diag_net_recv_errors_rate": round(float(diag_net_recv_errors_rate[i]), 5),
                    "diag_memory_failures_rate": round(float(diag_mem_failures_rate[i]), 5),
                    # Causal warm-up-calibrated normalized metrics (zero future/label leakage)
                    "cpu_rel_norm": round(cpu_rel_norm, 5),
                    "mem_rel_norm": round(mem_rel_norm, 5),
                    "lat_rel_norm": round(lat_rel_norm, 5),
                    "tail_amp_norm": round(tail_amp_norm, 5),
                    "pod_uptime_sec": pod_uptime_sec,
                    "is_anomaly": bool(is_anom_arr[i]),
                }
            )

        render_progress("Building 5s dataset", exp_idx, len(exp_folders), start_time)

    df_final = pd.DataFrame(all_rows)
    df_final.to_csv(OUTPUT_CSV, index=False)
    print(
        f"\nCompleted! Saved {len(df_final):,} 5s cluster snapshots to {OUTPUT_CSV} "
        f"(skipped {skipped} folders)"
    )
    if not df_final.empty:
        print("\nClass distribution by fault_type & is_anomaly:")
        print(df_final.groupby(["fault_type", "is_anomaly"]).size())
        print("\nMean causal-calibrated features by fault_type & is_anomaly:")
        print(
            df_final.groupby(["fault_type", "is_anomaly"])[
                ["cpu_rel_norm", "mem_rel_norm", "lat_rel_norm", "tail_amp_norm", "p95_latency_ms"]
            ].mean()
        )


if __name__ == "__main__":
    main()
