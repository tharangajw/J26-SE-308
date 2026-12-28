from fastapi.testclient import TestClient

from app.core.config import compute_advisory_coupling_index
from app.main import app
from app.ml.scorer import predict_cscore

LOW = {
    "commit_freq": 0.2, "co_deploy_rate": 0.0, "api_changes": 0.0,
    "downstream_count": 0.0, "max_call_depth": 0.0, "sync_call_count": 0.0,
    "error_rate_pct": 0.0, "pod_restarts": 0.0,
}
HIGH = {
    "commit_freq": 5, "co_deploy_rate": 0.9, "api_changes": 6,
    "downstream_count": 5, "max_call_depth": 8, "sync_call_count": 10,
    "cpu_spike_pct": 90, "mem_spike_pct": 85, "error_rate_pct": 20, "pod_restarts": 6,
}


def test_scores_in_range_and_ordered():
    low, high = predict_cscore(LOW), predict_cscore(HIGH)
    print("LOW:", low["cscore"], "HIGH:", high["cscore"])
    assert 0 <= low["cscore"] <= 100
    assert 0 <= high["cscore"] <= 100
    assert high["cscore"] > low["cscore"]


def test_advisory_coupling_index_equivalence():
    cases = [
        (0, 0.0),          # zero values
        (24, 1.0),         # max commit frequency (24) & max co-deploy rate
        (24, 0.0),         # max commit frequency, zero co-deploy
        (36, 0.5),         # above 24 commits (clamped to 1.0)
        (100, 1.0),        # far above 24 commits
        (12, 0.3333),      # fractional co-deployment rate
        (6, 0.7501),       # boundary rounding
        (24.0, 0.001),     # exact 0.5005 boundary
        (5, 0.25),         # normal production-like
        (18, 0.42),        # normal production-like
    ]
    for commit_freq, co_deploy_rate in cases:
        legacy = round(0.5 * min(commit_freq / 24.0, 1.0) + 0.5 * co_deploy_rate, 3)
        assert compute_advisory_coupling_index(commit_freq, co_deploy_rate) == legacy


def test_score_and_dashboards_preserve_advisory_coupling_and_ml_interaction(monkeypatch, tmp_path):
    from app.core import db

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test_stage3.db"))
    db.init_db()
    repo = db.add_repo("owner/stage3-repo", installation_id=1)

    sample = {
        "commit_freq": 12.0,
        "co_deploy_rate": 0.5,
        "api_changes": 0.0,
        "downstream_count": 1.0,
        "max_call_depth": 2.0,
        "sync_call_count": 1.0,
        "cpu_spike_pct": 20.0,
        "mem_spike_pct": 30.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 0.0,
    }
    expected_advisory = round(0.5 * min(12.0 / 24.0, 1.0) + 0.5 * 0.5, 3)  # 0.5
    expected_ml_interaction = round(12.0 * 0.5, 4)  # 6.0

    client = TestClient(app)
    score_res = client.post("/score", json=sample).json()
    assert score_res["advisory_coupling_index"] == expected_advisory
    assert score_res["ml_coupling_index"] == expected_ml_interaction

    db.save_run(repo["id"], 101, "sha101", "orders-service", score_res)
    db.save_canary_run(
        repo_id=repo["id"],
        service_name="orders-service",
        features={k: sample[k] for k in ("max_call_depth", "sync_call_count", "cpu_spike_pct", "mem_spike_pct", "error_rate_pct", "pod_restarts")},
        pr_number=101,
        cscore=score_res["cscore"],
        decision=score_res["decision"],
    )

    monkeypatch.setattr("app.api.dashboards._maybe_sync_github_repos", lambda: None)
    p1_dash = client.get("/api/phase1/dashboard").json()
    assert p1_dash["recentPRs"][0]["couplingIndex"] == expected_advisory

    cicd = client.get("/api/cicd/overview").json()
    assert cicd["runs"][0]["phase1"]["couplingIndex"] == expected_advisory

    p3_dash = client.get("/api/phase3/dashboard").json()
    assert p3_dash["latest"]["featureVector"]["couplingIndex"] == expected_advisory
    assert cicd["runs"][0]["phase3"]["cpuSpikePct"] == 20.0
    assert cicd["runs"][0]["phase3"]["memSpikePct"] == 30.0
    assert p3_dash["services"][0]["cpuSpikePct"] == 20.0
    assert p3_dash["services"][0]["memSpikePct"] == 30.0
    assert score_res["features"]["cpu_spike_pct"] == 20.0
    assert score_res["features"]["mem_spike_pct"] == 30.0


def test_cpu_memory_reporting_only_does_not_influence_low_risk_or_high_risk():
    base_low = {
        "commit_freq": 1.0,
        "co_deploy_rate": 0.0,
        "api_changes": 0.0,
        "downstream_count": 0.0,
        "max_call_depth": 2.0,
        "sync_call_count": 1.0,
        "error_rate_pct": 0.0,
        "pod_restarts": 0.0,
    }
    # A: CPU = 100%, memory = 35%, ML LOW_RISK -> remains LOW_RISK
    res_a = predict_cscore({**base_low, "cpu_spike_pct": 100.0, "mem_spike_pct": 35.0})
    assert res_a["ml_decision"] == "LOW_RISK"
    assert res_a["decision"] == "LOW_RISK"
    assert "phase3_slo_breach_synthesis" not in res_a["governance_overrides"]
    assert res_a["features"]["cpu_spike_pct"] == 100.0
    assert res_a["features"]["mem_spike_pct"] == 35.0

    # B: CPU = 20%, memory = 20%, same ML inputs -> identical decision & cscore to A
    res_b = predict_cscore({**base_low, "cpu_spike_pct": 20.0, "mem_spike_pct": 20.0})
    assert res_b["decision"] == res_a["decision"] == "LOW_RISK"
    assert res_b["cscore"] == res_a["cscore"]
    assert res_b["ml_cscore"] == res_a["ml_cscore"]
    assert res_b["governance_overrides"] == res_a["governance_overrides"]

    # C: CPU = 100%, memory = 100%, ML HIGH_RISK -> identical to CPU = 20%, memory = 20%
    res_c_high = predict_cscore({**HIGH, "cpu_spike_pct": 100.0, "mem_spike_pct": 100.0})
    res_c_low_res = predict_cscore({**HIGH, "cpu_spike_pct": 20.0, "mem_spike_pct": 20.0})
    assert res_c_high["decision"] == "HIGH_RISK"
    assert res_c_high["cscore"] == res_c_low_res["cscore"]
    assert res_c_high["ml_cscore"] == res_c_low_res["ml_cscore"]
    assert res_c_high["governance_overrides"] == res_c_low_res["governance_overrides"]


def test_unrelated_governance_rules_preserved():
    # Phase 2 blast_radius guardrail
    p2_res = predict_cscore({
        "commit_freq": 0.5, "co_deploy_rate": 0.0, "api_changes": 1.0, "downstream_count": 2.0,
        "max_call_depth": 1.0, "sync_call_count": 0.0, "cpu_spike_pct": 10.0, "mem_spike_pct": 10.0,
        "error_rate_pct": 0.0, "pod_restarts": 0.0,
    })
    assert p2_res["decision"] == "HIGH_RISK"
    assert p2_res["cscore"] >= 98.0
    assert "phase2_blast_radius_guardrail" in p2_res["governance_overrides"]

    # Phase 3 non-CPU/mem SLO triggers (pod_restarts >= 2, error_rate_pct > 5.0, max_call_depth > 3, sync_call_count > 4)
    for override_fields in (
        {"pod_restarts": 2.0},
        {"error_rate_pct": 6.0},
        {"max_call_depth": 4.0},
        {"sync_call_count": 5.0},
    ):
        slo_res = predict_cscore({
            "commit_freq": 1.0, "co_deploy_rate": 0.0, "api_changes": 0.0, "downstream_count": 0.0,
            "max_call_depth": 1.0, "sync_call_count": 0.0, "cpu_spike_pct": 15.0, "mem_spike_pct": 20.0,
            "error_rate_pct": 0.0, "pod_restarts": 0.0, **override_fields,
        })
        assert slo_res["decision"] == "HIGH_RISK"
        assert "phase3_slo_breach_synthesis" in slo_res["governance_overrides"]
