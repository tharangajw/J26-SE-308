#All observability scoring and correlation calculations live here.

import math   #to check finite numbers
from datetime import datetime, timezone  #generate timestamps in UTC for blind-spot records
from typing import Any  #flexible typing for telemetry values that may be missing or malformed

# Saaty's random-index values used to determine whether a pairwise AHP matrix is consistent.
RI = {1: 0.0, 2: 0.0, 3: 0.58, 4: 0.90, 5: 1.12, 6: 1.24, 7: 1.32, 8: 1.41, 9: 1.45, 10: 1.49}
PILLAR_LABELS = ["Metrics Coverage", "Trace Propagation", "Log Structural Integrity"]

# Relative importance matrix for the three observability pillars.
PILLAR_MATRIX = [[1.0, 1.0, 1.2], [1.0, 1.0, 1.2], [1 / 1.2, 1 / 1.2, 1.0]]

# Calculate pillar weights and consistency metrics using pairwise AHP.
def run_ahp(matrix: list[list[float]], labels: list[str]) -> dict[str, Any]:
  
    n = len(matrix)
    # Normalize each column, then average the normalized rows to derive weights.
    col_sums = [sum(matrix[r][c] for r in range(n)) for c in range(n)]
    normalised = [[matrix[r][c] / col_sums[c] for c in range(n)] for r in range(n)]  #normalize each column by dividing each element by the sum of its column
    weights = [sum(row) / n for row in normalised]  #take the average of each row to get the weight for each pillar
    
    # Use the principal eigenvalue approximation and random-index ratio to assess the consistency of the preference matrix.
    w_sum = [sum(matrix[r][c] * weights[c] for c in range(n)) for r in range(n)]
    lambda_max = sum(w_sum[i] / weights[i] for i in range(n)) / n
    
    ci = (lambda_max - n) / (n - 1) if n > 1 else 0.0  #calculate Principal Eigenvalue approximation
    
    ri = RI.get(n, 1.49) #calclaute Consistency Index (CI)
    cr = ci / ri if ri else 0.0
    return {
        "matrix": matrix, "normalisedMatrix": normalised, "weights": weights, "labels": labels,
        "lambdaMax": lambda_max, "consistencyIndex": ci, "randomIndex": ri, "consistencyRatio": cr,
        "isConsistent": cr < 0.10, #check if the matrix is consistent
    }
#actual AHP result object
OBS_AHP = run_ahp(PILLAR_MATRIX, PILLAR_LABELS)

# Normalize a telemetry timestamp to milliseconds, or return None
def _timestamp_ms(val: Any) -> float | None:
    

    # Telemetry backends may return nanosecond, microsecond, or millisecond
    # timestamps, while correlation requires a common millisecond scale.
    try:
        n = float(val)
        return n / 1_000_000 if n > 1e17 else n / 1_000 if n > 1e14 else n * 1_000 if n < 1e11 else n   #convert the timestamp to milliseconds
    except (TypeError, ValueError):
        return None
    
# Service name normalization - Normalize a service name for consistent event matching.
def _service_name(value: Any) -> str:

    # Normalize service names so underscore and case differences do not prevent events from being correlated.
    return str(value or "").strip().lower().replace("_", "-")

# Pillar availability- Return whether a specific observability pillar is available.
def _pillar_available(snapshot: dict[str, Any], pillar: str) -> bool:

    # Prefer an explicit availability result, and fall back to the underlying source connection state for older snapshots.
    availability = snapshot.get("availability")
    if isinstance(availability, dict) and pillar in availability:
        return bool(availability[pillar])
    source_key = {"metrics": "prometheus", "traces": "jaeger", "logs": "loki"}[pillar]  #If old snapshot has no "availability", check the backend source connection state
    return bool(snapshot.get("sources", {}).get(source_key, False))

    #Even if the backend is connected , the acutal data is not available, "availabilty" is false
    #It will consider the backend connection of the old snapshot format

# Safe number Conversion -Convert a finite numeric value to float, otherwise return zero.
def _number_or_zero(value: Any) -> float:
    

    # Invalidtelemetry value sholud not impact the score, so treat non-numeric or infinite values as zero.
    try:
        number = float(value)
        return number if math.isfinite(number) else 0.0
    except (TypeError, ValueError):
        return 0.0


# ==================== CCI: TIME-WINDOW CORRELATION ====================

# Normalize timestamps to milliseconds, then allow matching events from the same service (or an unknown service) when they are within the 2-second window.
def _within_window(left: dict[str, Any], right: dict[str, Any], window_ms: int = 2_000) -> bool:
    """Check whether two telemetry events belong to compatible services and a time window."""

    lt, rt = _timestamp_ms(left.get("timestamp", left.get("time"))), _timestamp_ms(right.get("timestamp", right.get("time")))
    if lt is None or rt is None:
        return False
    ls, rs = _service_name(left.get("service")), _service_name(right.get("service"))
    return (not ls or not rs or "unknown" in {ls, rs} or ls == rs) and abs(lt - rt) <= window_ms

# Calculate pillar coverage, error-event correlation, and CCI blind spots.
def calculate_cci(snapshot: dict[str, Any]) -> dict[str, Any]:
    

    sources = snapshot["sources"]
    # Coverage is based on the availability of each telemetry pillar.
    error_count = int(snapshot["logs"]["errorCount"])
    error_rate = _number_or_zero(snapshot["traces"].get("errorRate"))
    
    # Pillar availabilty
    metrics_available = _pillar_available(snapshot, "metrics")
    traces_available = _pillar_available(snapshot, "traces")
    logs_available = _pillar_available(snapshot, "logs")
    
    # Missing Pillars
    missing = [name for name, ok in (
        ("Metrics", metrics_available),
        ("Traces", traces_available),
        ("Logs", logs_available),
    ) if not ok]
    
    #get unavailable pillar count
    available = 3 - len(missing)
    
    #Log error count and trace error rate
    logs, traces = snapshot["logs"].get("recentLogs", []), snapshot["traces"].get("samples", [])
    service_fault = snapshot.get("serviceFault") or {}
    error_logs = [item for item in logs if str(item.get("level", "")).upper() in {"ERROR", "CRITICAL"}]
    error_traces = [item for item in traces if item.get("isError")]
    trace_ids = {item.get("id") for item in traces if item.get("id")}
    log_trace_ids = {item.get("traceId") for item in logs if item.get("traceId") not in {None, "", "-"}}

    # ==================== CCI: ERROR LOG <-> ERROR TRACE MATCHING ====================
   
   # Trace-log matching
    matched_pairs, matched_trace_indexes = 0, set()
    
    #Take the traceID from each error log
    for log in error_logs:
        lid = log.get("traceId")
        
        #check each error trace
        for tidx, trace in enumerate(error_traces):
            #If traceID matches with Log traceID or within Timestamp window
            if tidx not in matched_trace_indexes and ((lid not in {None, "", "-"} and lid == trace.get("id")) or _within_window(log, trace)):
                
                # use matched trace index without matching one tarce with multiple logs
                matched_pairs += 1
                matched_trace_indexes.add(tidx)
                break


    #Correlation Confidence
    
    #observed events count-Error logs count, error tarces count,error rate>0 is 1 and when service is down is 1
    #count 1 event to a 1 signal because of using max function
    observed_events = max(len(error_logs), len(error_traces), 1 if error_rate > 0 else 0, 1 if service_fault.get("type") == "SERVICE_DOWN" else 0)
    
    #observed events should not be greater than matched events
    matched_events = 0 if observed_events == 0 else min(matched_pairs, observed_events)
    
    #if all 3 pillars are available and no missing pillar then correlation confidence is 100%
    correlation_confidence = 100.0 if not missing else 0.0 if observed_events == 0 else round((matched_events / observed_events) * 100, 2)

    # ==================== CCI: BLIND-SPOT CLASSIFICATION ====================
    # Record missing pillars, missing log trace IDs, service outages, and
    # observed trace/log context that could not be correlated.
    now_iso = datetime.now(timezone.utc).isoformat()
    def _spot(pillars: list[str], reason: str | None = None, trace_ok: bool | None = None, log_ok: bool | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {
            "timestamp_utc": now_iso,
            "has_metric": metrics_available,
            "has_trace": traces_available if trace_ok is None else trace_ok,
            "has_log": logs_available if log_ok is None else log_ok,
            "missing_pillars": pillars,
        }
        if reason: d["reason"] = reason
        return d

    blind_spots = []
    
    # Flag a blind spot when service is down or stopped reporting while observability backends are reachable.
    if service_fault.get("type") == "SERVICE_DOWN":
        missing_svcs = service_fault.get("missingServices")
        if isinstance(missing_svcs, list) and missing_svcs:
            for svc in missing_svcs:
                blind_spots.append(_spot(
                    ["Service telemetry: " + str(svc)],
                    "Previously monitored service stopped reporting telemetry or went down while observability backends remain reachable.",
                ))
        else:
            blind_spots.append(_spot(
                ["Service telemetry: " + str(service_fault.get("service") or "selected service")],
                "The selected service is down while the observability backends remain reachable.",
            ))
    # Flag a blind spot when any unavailable telemetry pillar is detected.
    if missing:
        blind_spots.append(_spot(missing))
        
    # Flag a blind spot for error logs that have no trace ID.
    if error_logs and any(item.get("traceId") in {None, "", "-"} for item in error_logs):
        blind_spots.append(_spot(["Trace context propagation"], "Error logs were received without a trace identifier.", trace_ok=bool(error_traces)))
    
    # Flag a blind spot for observed trace/log IDs when no error log and trace can be matched.
    if observed_events and (trace_ids or log_trace_ids) and not matched_pairs:
        blind_spots.append(_spot(["Trace-log context correlation"], "No shared trace identifier was found in the current observation window.", trace_ok=bool(trace_ids), log_ok=bool(log_trace_ids)))

    # ==================== CCI INDEX: COVERAGE x CORRELATION ====================
  
    # Available pillars count as a percentage
    # ( 3 pillars → 100%, 2 pillars → 66.7%, 1 pillar → 33.3%, 0 pillars → 0% )
    coverage_score = (available / 3) * 100
    
    # If there are events CCI = Coverage × Correlation Confidence
    # If there are no events, CCI = Coverage
    cci_index = round(coverage_score * (correlation_confidence / 100)) if observed_events else round(coverage_score)
    return {
        "cci_index": cci_index,
        "total_events": observed_events,
        "matched_events": matched_events,
        "matched_trace_log_ids": len(trace_ids & log_trace_ids),
        "correlation_confidence": correlation_confidence,
        "sampling_warning": "Trace query reached its collection limit; sampling completeness should be reviewed." if len(traces) >= 100 else None,
        "blind_spots": blind_spots,
        "pillar_coverage": {
            "metric": int(metrics_available),
            "trace": int(traces_available),
            "log": int(logs_available),
        },
        "event_source": "prometheus" if sources.get("prometheus") else "jaeger" if sources.get("jaeger") else "loki",
    }

# O-score Calculation - Calculate the weighted observability score and apply the blind-spot penalty.
def calculate_observability(snapshot: dict[str, Any]) -> dict[str, Any]:
    
    #If pillars are available is 1.0 else 0.0
    metrics, traces, logs = (
        1.0 if _pillar_available(snapshot, pillar) else 0.0
        for pillar in ("metrics", "traces", "logs")
    )
    cci = calculate_cci(snapshot)
    
    # AHP weights
    w = OBS_AHP["weights"]
    
    #Raw O-Score
    raw_score = (metrics * w[0] + traces * w[1] + logs * w[2]) * 100
    
    # ==================== O-SCORE: BLIND-SPOT PENALTY ====================
    
    # Deduct 2 points per detected blind spot, capped at 15, without going below 0.
    penalty = min(len(cci["blind_spots"]) * 2, 15)
    
    #Score will not go below 0
    score = max(0.0, raw_score - penalty)
    
    #Status & Matuarity Classification
    status = "HEALTHY" if score >= 80 else "WARNING" if score >= 60 else "CRITICAL"
    
    maturity = "Proactive" if score >= 80 else "Intermediate" if score >= 50 else "Reactive"
    
    # Verification percentage
    # Available pillar percentage
    source_coverage = round((sum((metrics, traces, logs)) / 3) * 100, 2)
    
    # Validation checks for score, CCI index, and AHP consistency ratio
    score_valid, cci_valid, ahp_consistent = 0 <= score <= 100, 0 <= cci["cci_index"] <= 100, OBS_AHP["consistencyRatio"] < 0.10
    verification_pct = round(max(0.0, min(100.0, (source_coverage * 0.4 + cci["correlation_confidence"] * 0.4 + (100.0 if ahp_consistent else 0.0) * 0.1 + (100.0 if score_valid and cci_valid else 0.0) * 0.1 - penalty))), 2)

    #Final output
    return {
        "oScore": round(score, 2),  # final observability score
        "cciIndex": cci["cci_index"], # correlation index
        "blindSpotCount": len(cci["blind_spots"]),  #blind spots count
        "status": status, # HEALTHY/WARNING/CRITICA
        "maturity": maturity,  # Proactive/Intermediate/Reactive
        "ahp": OBS_AHP, # AHP result object
        "cciData": cci,
        "scoreBreakdown": {    # Score breakdown details
            "metricsCoverage": metrics,
            "tracePropagation": traces,
            "logStructuralIntegrity": logs,
            "weightedRawScore": round(raw_score, 2),
            "blindSpotPenalty": penalty,
        },
        "verification": {    # verification details
            "status": "VERIFIED" if score_valid and cci_valid and ahp_consistent else "REVIEW_REQUIRED",
            "verificationPercentage": verification_pct,
            "sourceCoveragePct": source_coverage,
            "correlationConfidencePct": cci["correlation_confidence"],
            "ahpConsistencyRatio": round(OBS_AHP["consistencyRatio"], 6),
            "ahpConsistent": ahp_consistent,
            "scoreRangeValid": score_valid,
            "cciRangeValid": cci_valid,
            "blindSpotPenalty": penalty,
        },
    }
