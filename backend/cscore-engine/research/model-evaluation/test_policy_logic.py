"""Synthetic Unit-Test Fixtures for Governance Software Behavior ONLY.

NOTE: These are software logic tests for missing/invalid evidence, execution_failed,
OOMKilled, and confirmed endpoint consumer impact. They do NOT represent dataset
evaluation or real-world model performance claims.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_policy_ablation import evaluate_policy_row  # noqa: E402

SAFE_ROW = {
    "commit_freq": 2.0,
    "co_deploy_rate": 0.0,
    "coupling_index": 0.0,
    "api_changes": 0.0,
    "downstream_count": 0.0,
    "blast_radius": 0.0,
    "max_call_depth": 1.0,
    "sync_call_count": 0.0,
    "error_rate_pct": 0.0,
    "pod_restarts": 0.0,
}


def test_logic_incomplete_and_missing_evidence_fail_closed():
    for pol in ("P1", "P2", "P3_STRICT", "P3_CONSERVATIVE"):
        res = evaluate_policy_row(SAFE_ROW, ml_prob=0.05, thr=0.405, policy=pol, evidence_complete=False)
        assert res["state"] == "INCOMPLETE"
        assert res["blocked"] == 1


def test_logic_execution_failed_and_oom_evidence_block():
    for pol in ("P1", "P2", "P3_STRICT", "P3_CONSERVATIVE"):
        res_exec = evaluate_policy_row(SAFE_ROW, ml_prob=0.05, thr=0.405, policy=pol, execution_failed=True)
        assert res_exec["state"] == "HIGH_RISK"
        assert res_exec["blocked"] == 1

        res_oom = evaluate_policy_row(SAFE_ROW, ml_prob=0.05, thr=0.405, policy=pol, oom_killed=True)
        assert res_oom["state"] == "HIGH_RISK"
        assert res_oom["blocked"] == 1


def test_logic_confirmed_endpoint_consumer_blocks_while_static_blast_radius_is_elevated():
    static_row = {**SAFE_ROW, "api_changes": 1.0, "downstream_count": 2.0, "blast_radius": 2.0}

    # Static blast_radius > 0 alone is ELEVATED_RISK under P3_STRICT (not auto-blocked)
    res_static = evaluate_policy_row(static_row, ml_prob=0.10, thr=0.405, policy="P3_STRICT")
    assert res_static["state"] == "ELEVATED_RISK"
    assert res_static["blocked"] == 0

    # P3_CONSERVATIVE treats ELEVATED_RISK as blocked
    res_cons = evaluate_policy_row(static_row, ml_prob=0.10, thr=0.405, policy="P3_CONSERVATIVE")
    assert res_cons["state"] == "ELEVATED_RISK"
    assert res_cons["blocked"] == 1

    # Confirmed endpoint consumer impact -> HIGH_RISK & blocked even in P3_STRICT
    res_conf = evaluate_policy_row(static_row, ml_prob=0.10, thr=0.405, policy="P3_STRICT", confirmed_consumer_count=1)
    assert res_conf["state"] == "HIGH_RISK"
    assert res_conf["blocked"] == 1
