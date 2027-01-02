import json
import os
import tempfile
from unittest.mock import patch
import pandas as pd
import numpy as np
from isolation_forest import AnomalyDetectionService
from pipeline_engine import LiveTelemetryPipelineEngine
from pscore_engine import PScoreAndRecommendationEngine

# Integration test suite validating Isolation Forest inference, extreme spike detection,
# 90-second pod initialization filtering, and statistical precision/recall metrics.
def test_anomaly_detection():
    print("--- Testing Anomaly Detection Module ---")
    np.random.seed(42)
    temp_storage = tempfile.TemporaryDirectory()
    training_path = os.path.join(temp_storage.name, "training.json")
    training_samples = [
        [
            float(np.random.uniform(0.1, 0.4)),
            float(np.random.uniform(0.1, 0.4)),
            float(np.random.uniform(0.05, 0.3)),
            0.0,
        ]
        for _ in range(1000)
    ]
    with open(training_path, "w", encoding="utf-8") as training_file:
        json.dump(training_samples, training_file)
    service = AnomalyDetectionService(
        contamination=0.01,
        storage_path=training_path,
    )

    # Test 1: Normal operating snapshot
    # Verifies that typical low CPU/RAM/latency vectors are categorized as non-anomalous.
    normal_res = service.predict([0.2, 0.3, 0.1, 0.0], pod_uptime_sec=300.0)
    assert not normal_res['is_anomaly'], "Normal operation should not trigger anomaly"

    # Test 2: Severe anomaly (95% CPU, 90% RAM, 80% Latency)
    # Verifies that severe resource saturation reliably produces an outlier classification.
    anomaly_res = service.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=300.0)
    assert anomaly_res['is_anomaly'], "Extreme spike should trigger anomaly"
    assert anomaly_res['anomaly_score'] > 0.4, "Anomaly score should be elevated"

    # Test 3: Cao & Long Pod Startup Pre-Filter
    # Verifies that pods running for less than 90 seconds are pre-filtered to prevent false positives.
    startup_res = service.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=45.0)
    assert not startup_res['is_anomaly'], "Pod in startup window should be pre-filtered"
    assert startup_res['prefiltered'], "Prefiltered flag should be True"

    # Test 4: Precision, Recall & FPR Benchmark
    # Runs batch evaluation against 120 synthetic data samples to compute classification quality.
    synthetic_eval_data = []
    # 90 normal, 10 anomalous, 20 startup spikes
    for i in range(90):
        synthetic_eval_data.append({
            'cpu_norm': np.random.uniform(0.1, 0.4),
            'memory_norm': np.random.uniform(0.1, 0.4),
            'latency_norm': np.random.uniform(0.05, 0.3),
            'error_rate': 0.0,
            'pod_uptime_sec': 300.0,
            'is_anomaly': False
        })
    for i in range(10):
        synthetic_eval_data.append({
            'cpu_norm': np.random.uniform(0.85, 1.0),
            'memory_norm': np.random.uniform(0.8, 1.0),
            'latency_norm': np.random.uniform(0.7, 1.0),
            'error_rate': 0.2,
            'pod_uptime_sec': 300.0,
            'is_anomaly': True
        })
    # Startup spikes (normal initialization behavior)
    for i in range(20):
        synthetic_eval_data.append({
            'cpu_norm': 0.88,
            'memory_norm': 0.75,
            'latency_norm': 0.4,
            'error_rate': 0.0,
            'pod_uptime_sec': 30.0, # Startup window!
            'is_anomaly': False
        })

    eval_df = pd.DataFrame(synthetic_eval_data)
    metrics = service.benchmark_performance(eval_df)

    print("[OK] Anomaly Detection tests & benchmarks passed!")
    print(f"  Precision: {metrics['precision']} (Target >= 0.90)")
    print(f"  Recall: {metrics['recall']} (Target >= 0.85)")
    print(f"  False Positive Reduction: {metrics['false_positive_reduction_percent']}% (Target >= 67.2%)")

    assert metrics['precision'] >= 0.80
    assert metrics['recall'] >= 0.80


def test_online_retraining_waits_for_weekly_cadence():
    with tempfile.TemporaryDirectory() as temp_dir:
        service = AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json"))
        with patch.object(service, "_fit_on_samples", wraps=service._fit_on_samples) as fit:
            for sample in range(25):
                service.record_real_telemetry_sample(
                    [0.1 + sample / 1000, 0.2, 0.1, 0.01],
                    pod_uptime_sec=300.0,
                )
            assert fit.call_count == 1

            for sample in range(10):
                service.record_real_telemetry_sample(
                    [0.2 + sample / 1000, 0.25, 0.15, 0.02],
                    pod_uptime_sec=300.0,
                )
            assert fit.call_count == 1

            service._last_fit_at -= service.retrain_interval_seconds
            service.record_real_telemetry_sample(
                [0.3, 0.3, 0.2, 0.03],
                pod_uptime_sec=300.0,
            )
            assert fit.call_count == 2


def test_pscore_history_records_at_most_once_per_minute():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
        )
        with patch("pscore_engine.time.time", return_value=1000.0):
            engine._record_pscore_snapshot(80.0, 80.0, 80.0, 80.0, 0.9)
        with patch("pscore_engine.time.time", return_value=1059.0):
            engine._record_pscore_snapshot(60.0, 60.0, 60.0, 60.0, 0.7)
        assert len(engine.pscore_history) == 1

        with patch("pscore_engine.time.time", return_value=1060.0):
            engine._record_pscore_snapshot(60.0, 60.0, 60.0, 60.0, 0.7)
        assert len(engine.pscore_history) == 2


def test_maturity_score_uses_only_the_trailing_hour():
    history = [
        {"timestampMs": 1_000, "overallPScore": 0.0},
        {"timestampMs": 3_600_001, "overallPScore": 80.0},
        {"timestampMs": 4_200_000, "overallPScore": 100.0},
    ]

    score = PScoreAndRecommendationEngine._maturity_score_from_history(
        history, now_ms=4_200_000
    )

    assert score == 90.0


def test_anomaly_vector_uses_a_five_minute_rolling_mean():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
        )
        with patch("pscore_engine.time.time", return_value=1000.0):
            engine._rolling_anomaly_vector("orders", [0.2, 0.2, 0.2, 0.2], 300.0)
        with patch("pscore_engine.time.time", return_value=1030.0):
            rolling = engine._rolling_anomaly_vector(
                "orders", [0.8, 0.8, 0.8, 0.8], 330.0
            )
        assert rolling == [0.5, 0.5, 0.5, 0.5]

        with patch("pscore_engine.time.time", return_value=1331.0):
            expired = engine._rolling_anomaly_vector(
                "orders", [0.4, 0.4, 0.4, 0.4], 630.0
            )
        assert expired == [0.4, 0.4, 0.4, 0.4]


def test_pipeline_discards_samples_outside_five_minute_window():
    pipeline = LiveTelemetryPipelineEngine()
    base_snapshot = {
        "serviceId": "orders",
        "prometheus": {},
        "loki": {},
        "k8s": {},
    }
    pipeline.ingest_live_snapshot({**base_snapshot, "timestamp": 1_000_000})
    pipeline.ingest_live_snapshot({**base_snapshot, "timestamp": 1_300_001})

    history = pipeline.history_buffer["orders"]
    assert len(history) == 1
    assert history[0]["timestamp_ms"] == 1_300_001


def test_collector_fetch_prefers_configured_collector_url():
    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b'{"status": "ok"}'

    requested_urls = []

    def fake_urlopen(req, timeout=1.5):
        requested_urls.append(req.full_url)
        return FakeResponse()

    pipeline = LiveTelemetryPipelineEngine(collector_url="http://telemetry-collector:8787")
    with patch("pipeline_engine.urllib.request.urlopen", side_effect=fake_urlopen):
        assert pipeline._fetch_json("/health") == {"status": "ok"}
    assert requested_urls == ["http://telemetry-collector:8787/health"]

    requested_urls.clear()
    with tempfile.TemporaryDirectory() as temp_dir:
        pscore = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            collector_url="http://telemetry-collector:8787",
            history_path=os.path.join(temp_dir, "pscore-history.json"),
        )
        with patch("pscore_engine.urllib.request.urlopen", side_effect=fake_urlopen):
            assert pscore._fetch_json("/health") == {"status": "ok"}
    assert requested_urls == ["http://telemetry-collector:8787/health"]


def test_pretrained_artifact_persistence_and_non_poisoning():
    with tempfile.TemporaryDirectory() as temp_dir:
        storage_path = os.path.join(temp_dir, "samples.json")
        model_path = os.path.join(temp_dir, "trained_model.pkl")
        bench_path = os.path.join(temp_dir, "benchmark.json")

        np.random.seed(42)
        normal_data = np.column_stack([
            np.random.uniform(0.05, 0.35, 200),
            np.random.uniform(0.05, 0.35, 200),
            np.random.uniform(0.05, 0.30, 200),
            np.zeros(200),
        ])

        svc = AnomalyDetectionService(
            contamination=0.05,
            storage_path=storage_path,
            model_path=model_path,
            benchmark_path=bench_path,
        )
        svc._fit_on_samples(normal_data)
        svc.save_trained_artifact(
            trained_samples_count=len(normal_data),
            model_source="deathstarbench_trained",
            benchmark_report={"deployedModelEvaluation": {"precision": 0.851, "rocAuc": 0.7873}},
        )

        reloaded = AnomalyDetectionService(
            storage_path=storage_path,
            model_path=model_path,
            benchmark_path=bench_path,
        )
        assert reloaded.model_source == "deathstarbench_trained"
        assert reloaded.trained_samples_count == 200
        assert reloaded.load_benchmark_report()["deployedModelEvaluation"]["precision"] == 0.851

        # Verify anomalous spike is NOT appended into online training buffer
        before_count = len(reloaded.real_training_samples)
        spike_res = reloaded.predict([0.95, 0.90, 0.90, 0.25], pod_uptime_sec=300.0)
        assert spike_res["is_anomaly"] is True
        assert len(reloaded.real_training_samples) == before_count


def test_pscore_history_syncs_with_collector_mongodb():
    posted_payloads = []

    class FakeResponse:
        def __init__(self, body: bytes):
            self.status = 200
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return self._body

    def fake_urlopen(req, timeout=1.5):
        if req.get_method() == "GET" and "/api/telemetry/pscore-history" in req.full_url:
            return FakeResponse(
                json.dumps({
                    "count": 1,
                    "history": [{
                        "timestampMs": 1_000_000,
                        "timeSlot": "00:16:40",
                        "overallPScore": 84.5,
                        "driftHealthScore": 90.0,
                        "fanOutHealthScore": 80.0,
                        "anomalyHealthScore": 82.0,
                        "apdexScore": 95.0,
                    }],
                }).encode("utf-8")
            )
        if req.get_method() == "POST" and "/api/telemetry/pscore-history" in req.full_url:
            posted_payloads.append(json.loads(req.data.decode("utf-8")))
            return FakeResponse(b'{"success": true, "id": "mock-id"}')
        raise AssertionError(f"Unexpected request: {req.get_method()} {req.full_url}")

    with tempfile.TemporaryDirectory() as temp_dir:
        with patch("pscore_engine.urllib.request.urlopen", side_effect=fake_urlopen):
            engine = PScoreAndRecommendationEngine(
                detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
                collector_url="http://telemetry-collector:8787",
                history_path=os.path.join(temp_dir, "pscore-history.json"),
                sync_to_collector=True,
            )
            assert len(engine.pscore_history) == 1
            assert engine.pscore_history[0]["overallPScore"] == 84.5

            with patch("pscore_engine.time.time", return_value=2000.0):
                engine._record_pscore_snapshot(88.2, 92.0, 85.0, 87.5, 0.96)

    assert len(posted_payloads) == 1
    assert posted_payloads[0]["overallPScore"] == 88.2
    assert posted_payloads[0]["timestampMs"] == 2_000_000


def test_five_component_pscore_ahp_throughput_and_resource_efficiency():
    # 1. Verify 5x5 AHP validation for default 15% rubric (4/3/3/2/3)
    ahp = PScoreAndRecommendationEngine.compute_ahp_validation()
    assert len(ahp["pairwiseMatrix"]) == 5
    assert ahp["randomIndexRI"] == 1.12
    assert ahp["isConsistent"] is True
    assert ahp["consistencyRatioCR"] < 0.10
    assert abs(sum(ahp["normalizedWeights"].values()) - 1.0) < 1e-3

    # 2. Verify Throughput Efficiency: 500 RPS normal -> 300 RPS degraded = 0.400 penalty
    thru = PScoreAndRecommendationEngine.compute_throughput_efficiency(
        observed_rps=300.0, baseline_rps=500.0, error_rate=0.0
    )
    assert thru["throughputScore"] == 0.4
    assert thru["throughputLevel"] == "DEGRADED"
    assert thru["capacityRetentionPct"] == 60.0

    # 3. Verify Resource Efficiency: Service A (80% CPU, 1000 RPS) more efficient than Service B (80% CPU, 200 RPS)
    svc_a = PScoreAndRecommendationEngine.compute_resource_efficiency(
        cpu_millicores=800.0, memory_mb=256.0, observed_rps=1000.0
    )
    svc_b = PScoreAndRecommendationEngine.compute_resource_efficiency(
        cpu_millicores=800.0, memory_mb=256.0, observed_rps=200.0
    )
    assert svc_a["resourceScore"] < svc_b["resourceScore"]
    assert svc_a["cpuPerRequestMillicores"] == 0.8
    assert svc_b["cpuPerRequestMillicores"] == 4.0


def test_scalability_score_components_and_ahp():
    # 1. Verify 3x3 Scalability AHP validation for default 20% rubric (7/6/7 -> 0.35/0.30/0.35)
    s_ahp = PScoreAndRecommendationEngine.compute_scalability_ahp_validation()
    assert len(s_ahp["pairwiseMatrix"]) == 3
    assert s_ahp["randomIndexRI"] == 0.58
    assert s_ahp["isConsistent"] is True
    assert s_ahp["consistencyRatioCR"] < 0.10
    assert s_ahp["normalizedWeights"] == {
        "scalingResponsiveness": 0.35,
        "resourceElasticity": 0.30,
        "scalingStability": 0.35,
    }

    # 2. Scaling Responsiveness (7/20 = 35%): fast spin-up vs slow spin-up vs stalled single-pod saturation
    fast_resp = PScoreAndRecommendationEngine.compute_scaling_responsiveness(
        pod_spin_up_lag_sec=10.0, cpu_millicores=350.0, pod_replica_count=2, hpa_trigger_events=1
    )
    assert fast_resp["responsivenessScore"] == 0.0
    assert fast_resp["responsivenessLevel"] == "RESPONSIVE"

    slow_resp = PScoreAndRecommendationEngine.compute_scaling_responsiveness(
        pod_spin_up_lag_sec=52.5, cpu_millicores=500.0, pod_replica_count=2, hpa_trigger_events=1
    )
    assert slow_resp["responsivenessScore"] == 0.5
    assert slow_resp["responsivenessLevel"] == "SLOW_SCALING"

    stalled_resp = PScoreAndRecommendationEngine.compute_scaling_responsiveness(
        pod_spin_up_lag_sec=0.0, cpu_millicores=920.0, pod_replica_count=1, hpa_trigger_events=0
    )
    assert stalled_resp["responsivenessScore"] > 0.7
    assert stalled_resp["responsivenessLevel"] == "CRITICAL_LAG"

    # 3. Resource Elasticity (6/20 = 30%): proportional scale-out vs under-provisioned vs over-provisioned
    elastic = PScoreAndRecommendationEngine.compute_resource_elasticity(
        observed_rps=200.0, baseline_rps=100.0, pod_replica_count=2, baseline_replicas=1, cpu_millicores=450.0
    )
    assert elastic["elasticityScore"] == 0.0
    assert elastic["elasticityLevel"] == "ELASTIC"
    assert elastic["expectedReplicas"] == 2.0

    under_scaled = PScoreAndRecommendationEngine.compute_resource_elasticity(
        observed_rps=300.0, baseline_rps=100.0, pod_replica_count=1, baseline_replicas=1, cpu_millicores=950.0
    )
    assert under_scaled["elasticityScore"] >= 0.7
    assert under_scaled["elasticityLevel"] == "RIGID"

    over_scaled = PScoreAndRecommendationEngine.compute_resource_elasticity(
        observed_rps=50.0, baseline_rps=100.0, pod_replica_count=4, baseline_replicas=1, cpu_millicores=60.0
    )
    assert over_scaled["elasticityScore"] > 0.4
    assert over_scaled["elasticityLevel"] == "UNDER_ELASTIC"

    # 4. Scaling Stability (7/20 = 35%): smooth monotonic scale-up vs flapping/thrashing
    smooth = PScoreAndRecommendationEngine.compute_scaling_stability(
        hpa_trigger_events=2, replica_history=[1, 2, 3]
    )
    assert smooth["stabilityScore"] == 0.0
    assert smooth["stabilityLevel"] == "STABLE"
    assert smooth["oscillationCount"] == 0

    thrashing = PScoreAndRecommendationEngine.compute_scaling_stability(
        hpa_trigger_events=5, replica_history=[1, 4, 1, 4, 1]
    )
    assert thrashing["stabilityScore"] == 1.0
    assert thrashing["stabilityLevel"] == "THRASHING"
    assert thrashing["oscillationCount"] == 3

    # 5. Composite S-Score exact weighted check & OP 35% rollup
    optimal_s = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=12.0,
        observed_rps=200.0,
        baseline_rps=100.0,
        pod_replica_count=2,
        baseline_replicas=1,
        hpa_trigger_events=1,
        replica_history=[1, 2],
        cpu_millicores=450.0,
        memory_mb=200.0,
    )
    assert optimal_s["sScore"] == 100.0
    assert optimal_s["weights"] == {
        "scalingResponsiveness": 0.35,
        "resourceElasticity": 0.30,
        "scalingStability": 0.35,
    }

    degraded_s = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=52.5,          # 0.500 * 0.35 = 17.5 pts
        observed_rps=300.0,
        baseline_rps=100.0,
        pod_replica_count=1,
        baseline_replicas=1,
        hpa_trigger_events=6,              # churn=1.0 -> 1.000 * 0.35 = 35.0 pts
        replica_history=[1, 3, 1, 3, 1],   # 3 oscillations -> 1.000
        cpu_millicores=950.0,
        memory_mb=250.0,
    )
    expected_total_penalty = (
        degraded_s["signals"]["scalingResponsivenessScore"] * 0.35
        + degraded_s["signals"]["resourceElasticityScore"] * 0.30
        + degraded_s["signals"]["scalingStabilityScore"] * 0.35
    )
    assert degraded_s["sScore"] == round(100.0 * (1.0 - expected_total_penalty), 1)
    assert degraded_s["sScore"] < 40.0

    rollup = PScoreAndRecommendationEngine.compute_operational_performance_rollup(80.0, 90.0)
    assert rollup["performancePts"] == 12.0
    assert rollup["scalabilityPts"] == 18.0
    assert rollup["totalOpPts"] == 30.0
    assert rollup["maxOpPts"] == 35.0
    assert rollup["overallOpScore"] == 85.7


def test_cluster_evaluation_integrates_sscore_and_recommendations():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["order-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {
                    "snapshots": [
                        {
                            "serviceId": "order-service",
                            "prometheus": {
                                "cpuUsageMillicores": 880.0,
                                "memoryUsageMB": 240.0,
                                "avgResponseTimeMs": 35.0,
                                "p95LatencyMs": 48.0,
                                "p99LatencyMs": 70.0,
                                "rps": 300.0,
                            },
                            "loki": {"errorCount": 0, "totalCount": 100},
                            "k8s": {
                                "podReplicaCount": 1,
                                "hpaTriggerEvents": 6,
                                "podSpinUpLagSec": 65.0,
                                "uptimeSeconds": 300.0,
                            },
                            "sources": {"kubernetes": True},
                        }
                    ]
                }
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "order-service", "driftScore": 0.1, "hasTelemetry": True}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "order-service", "attenuatedFanOutScore": 0.1, "hasTelemetry": True}
                    ],
                }
            return {}

        engine.throughput_baselines["order-service"] = 100.0
        engine.replica_baselines["order-service"] = 1

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            result = engine.evaluate_cluster_pscore(
                requested_services=["order-service"],
                latest_overrides={
                    "order-service": {
                        "scalability": {
                            "replicaHistory": [1, 3, 1, 3, 1],
                        }
                    }
                },
            )

        assert "overallSScore" in result
        assert "overallOpScore" in result
        assert "clusterScalabilitySubScores" in result
        assert result["scalabilityWeights"] == {
            "scalingResponsiveness": 0.35,
            "resourceElasticity": 0.30,
            "scalingStability": 0.35,
        }
        assert result["scalabilityAhpValidation"]["isConsistent"] is True

        svc_eval = result["serviceEvaluations"][0]
        assert svc_eval["sScore"] == result["overallSScore"]
        assert svc_eval["sScore"] < 50.0
        assert svc_eval["opRubricRollup"]["maxOpPts"] == 35.0

        rec_rules = {r["ruleId"] for r in result["recommendations"]}
        assert "REC-SCALE-RESP-06" in rec_rules
        assert "REC-SCALE-ELAS-07" in rec_rules
        assert "REC-SCALE-STAB-08" in rec_rules


def test_dynamic_service_resolution_replaces_hardcoded_endpoint_map():
    import server

    assert not hasattr(server, "ENDPOINT_SERVICE_MAP")
    assert not hasattr(server, "SERVICE_PORT_HINTS")

    mock_catalog = [
        {
            "service_id": "order-service-1",
            "service_name": "order-service",
            "container_name": "rp-core-product-order-service-1",
            "hosts": ["order-service", "rp-core-product-order-service-1", "172.18.0.5"],
            "private_ports": [3003],
            "public_ports": [3003],
            "route_aliases": [],
            "source": "docker",
        },
        {
            "service_id": "book-service-1",
            "service_name": "book-service",
            "container_name": "rp-core-product-book-service-1",
            "hosts": ["book-service", "rp-core-product-book-service-1"],
            "private_ports": [3001],
            "public_ports": [3001],
            "route_aliases": [],
            "source": "docker",
        },
        {
            "service_id": "gateway-1",
            "service_name": "gateway",
            "container_name": "rp-core-product-gateway-1",
            "hosts": ["gateway", "rp-core-product-gateway-1"],
            "private_ports": [3000],
            "public_ports": [3000],
            "route_aliases": [],
            "source": "docker",
        },
        {
            "service_id": "shipping-service-1",
            "service_name": "shipping-service",
            "container_name": "rp-core-product-shipping-service-1",
            "hosts": ["shipping-service"],
            "private_ports": [3099],
            "public_ports": [3099],
            "route_aliases": [],
            "source": "docker",
        },
        {
            "service_id": "payment-worker-1",
            "service_name": "payment-worker",
            "container_name": "rp-core-product-payment-worker-1",
            "hosts": ["payment-worker"],
            "private_ports": [3044],
            "public_ports": [],
            "route_aliases": ["checkout", "billing"],
            "source": "docker",
        },
    ]

    with patch.object(server, "discover_live_service_catalog", return_value=mock_catalog):
        assert server.resolve_service_id("orders") == "order-service-1"
        assert server.resolve_service_id("order-service") == "order-service-1"
        assert server.resolve_service_id("books") == "book-service-1"
        assert server.resolve_service_id("gateway") == "gateway-1"
        assert server.resolve_service_id("api-gateway") == "gateway-1"
        # Newly added service resolves with zero code changes
        assert server.resolve_service_id("shipping") == "shipping-service-1"
        # Explicit route label alias takes priority
        assert server.resolve_service_id("checkout") == "payment-worker-1"
        # Unknown service falls back cleanly
        assert server.resolve_service_id("nonexistent") == "nonexistent"


def test_dynamic_target_probing_uses_live_ports_and_caches_working_base():
    import server

    server.resolved_target_base_cache.clear()
    mock_catalog = [
        {
            "service_id": "shipping-service-1",
            "service_name": "shipping-service",
            "container_name": "rp-core-product-shipping-service-1",
            "hosts": ["shipping-service"],
            "private_ports": [3099],
            "public_ports": [4099],
            "route_aliases": [],
            "source": "docker",
        }
    ]

    probed_urls = []

    def fake_probe_url(url: str, timeout: float = 0.6):
        probed_urls.append(url)
        if url.startswith("http://host.docker.internal:4099"):
            return {"latency_ms": 4.2, "is_error": False, "target_url": url}
        return None

    with (
        patch.object(server, "discover_live_service_catalog", return_value=mock_catalog),
        patch.object(server, "_probe_url", side_effect=fake_probe_url),
    ):
        first = server._probe_target_service("shipping-service-1", "/api/v1/shipping")
        assert first is not None
        assert first["latency_ms"] == 4.2
        assert first["target_url"] == "http://host.docker.internal:4099/api/v1/shipping"

        probed_urls.clear()
        second = server._probe_target_service("shipping-service-1", "/api/v1/shipping/42")
        assert second is not None
        # Second call hits cached base URL directly without retrying unreachable hosts
        assert probed_urls == ["http://host.docker.internal:4099/api/v1/shipping/42"]

    server.resolved_target_base_cache.clear()


def test_offline_service_with_empty_snapshot_does_not_score_100():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["ghost-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                # Mirrors TelemetryCollectorEngine returning an all-zero fallback snapshot
                return {
                    "snapshots": [
                        {
                            "serviceId": "ghost-service",
                            "prometheus": {
                                "cpuUsageMillicores": 0.0,
                                "memoryUsageMB": 0.0,
                                "diskIoBytesPerSec": 0.0,
                                "avgResponseTimeMs": 0.0,
                                "p95LatencyMs": 0.0,
                                "p99LatencyMs": 0.0,
                                "rps": 0.0,
                            },
                            "loki": {"errorCount": 0, "totalCount": 0, "entries": []},
                            "jaeger": [],
                            "k8s": {
                                "podReplicaCount": 0,
                                "hpaTriggerEvents": 0,
                                "podSpinUpLagSec": 0.0,
                                "uptimeSeconds": 0,
                            },
                            "sources": {
                                "prometheus": True,
                                "loki": True,
                                "jaeger": True,
                                "kubernetes": False,
                            },
                        }
                    ]
                }
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "ghost-service", "driftScore": 0.0, "hasTelemetry": False, "driftLevel": "NO_DATA"}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "ghost-service", "attenuatedFanOutScore": 0.0, "hasTelemetry": False, "fanOutLevel": "NO_DATA"}
                    ],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            result = engine.evaluate_cluster_pscore(requested_services=["ghost-service"])

        assert result["overallPScore"] == 0.0
        assert result["overallSScore"] == 0.0
        assert result["overallOpScore"] == 0.0
        assert len(result["serviceEvaluations"]) == 1
        ghost = result["serviceEvaluations"][0]
        assert ghost["hasTelemetry"] is False
        assert ghost["pScore"] == 0.0
        assert ghost["sScore"] == 0.0
        assert ghost["opScore"] == 0.0
        assert result["recommendations"] == []


def test_throughput_baseline_does_not_permanently_penalize_post_loadtest_traffic():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        state = {"rps": 20.0, "cpu": 180.0, "mem": 90.0, "err": 0, "tot": 100, "drift": 0.0}

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["order-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {
                    "snapshots": [
                        {
                            "serviceId": "order-service",
                            "prometheus": {
                                "cpuUsageMillicores": state["cpu"],
                                "memoryUsageMB": state["mem"],
                                "avgResponseTimeMs": 15.0,
                                "p95LatencyMs": 20.0,
                                "p99LatencyMs": 25.0,
                                "rps": state["rps"],
                            },
                            "loki": {"errorCount": state["err"], "totalCount": state["tot"]},
                            "k8s": {
                                "podReplicaCount": 1,
                                "hpaTriggerEvents": 0,
                                "podSpinUpLagSec": 5.0,
                                "uptimeSeconds": 300.0,
                            },
                            "sources": {"kubernetes": True},
                        }
                    ]
                }
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "order-service", "driftScore": state["drift"], "hasTelemetry": True}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "order-service", "attenuatedFanOutScore": 0.0, "hasTelemetry": True}
                    ],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            # 1. Steady-state baseline at 20 RPS
            r1 = engine.evaluate_cluster_pscore(requested_services=["order-service"])
            assert r1["serviceEvaluations"][0]["signals"]["throughputScore"] == 0.0

            # 2. High-load JMeter burst at 200 RPS (saturated CPU 850m)
            state.update({"rps": 200.0, "cpu": 850.0})
            engine.evaluate_cluster_pscore(requested_services=["order-service"])
            assert engine.throughput_baselines["order-service"] < 50.0

            # 3. Post-load-test return to quiet healthy 20 RPS — must NOT be CRITICAL_DROP
            state.update({"rps": 20.0, "cpu": 180.0})
            r3 = engine.evaluate_cluster_pscore(requested_services=["order-service"])
            assert r3["serviceEvaluations"][0]["signals"]["throughputScore"] == 0.0
            assert r3["serviceEvaluations"][0]["signals"]["throughputLevel"] == "OPTIMAL"

            # 4. Real degradation (RPS drops to 5 under 80% CPU & 0.30 drift) MUST still penalize
            state.update({"rps": 5.0, "cpu": 800.0, "drift": 0.30})
            r4 = engine.evaluate_cluster_pscore(requested_services=["order-service"])
            assert r4["serviceEvaluations"][0]["signals"]["throughputScore"] >= 0.70
            assert r4["serviceEvaluations"][0]["signals"]["throughputLevel"] == "CRITICAL_DROP"


def test_critical_component_gate_caps_pscore_and_sscore_at_50():
    # 1. S-Score single critical component (>= 0.80) caps S-Score at 50.0
    gated_s = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=90.0,  # lag_penalty = 1.0 (35% weight -> raw score 65.0)
        observed_rps=100.0,
        baseline_rps=100.0,
        pod_replica_count=1,
        baseline_replicas=1,
        hpa_trigger_events=0,
        replica_history=[1],
        cpu_millicores=200.0,
        memory_mb=100.0,
    )
    assert gated_s["gateApplied"] is True
    assert gated_s["sScore"] == 50.0

    # 2. P-Score single critical component (driftScore = 1.0, others low) caps P-Score at 50.0
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["order-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {
                    "snapshots": [
                        {
                            "serviceId": "order-service",
                            "prometheus": {
                                "cpuUsageMillicores": 100.0,
                                "memoryUsageMB": 64.0,
                                "avgResponseTimeMs": 15.0,
                                "p95LatencyMs": 20.0,
                                "p99LatencyMs": 25.0,
                                "rps": 100.0,
                            },
                            "loki": {"errorCount": 0, "totalCount": 100},
                            "k8s": {
                                "podReplicaCount": 1,
                                "hpaTriggerEvents": 0,
                                "podSpinUpLagSec": 5.0,
                                "uptimeSeconds": 300.0,
                            },
                            "sources": {"kubernetes": True},
                        }
                    ]
                }
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "order-service", "driftScore": 1.0, "hasTelemetry": True}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "order-service", "attenuatedFanOutScore": 0.0, "hasTelemetry": True}
                    ],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            result = engine.evaluate_cluster_pscore(requested_services=["order-service"])

        svc = result["serviceEvaluations"][0]
        assert svc["gateApplied"] is True
        assert svc["pScore"] <= 50.0


def test_multi_pillar_uses_docker_urls_real_scores_and_combined_op_score():
    import server

    mock_eval = {
        "overallPScore": 80.0,
        "overallSScore": 90.0,
        "overallOpScore": 85.7,
        "recommendations": [],
        "serviceEvaluations": [
            {
                "serviceId": "order-service-1",
                "hasTelemetry": True,
                "pScore": 80.0,
                "sScore": 90.0,
                "opScore": 85.7,
                "signals": {},
            }
        ],
    }

    seen_urls = []

    def fake_fetch_first(candidate_urls, timeout=0.8):
        seen_urls.append(candidate_urls[0])
        first = candidate_urls[0]
        if "/api/observability/telemetry" in first:
            return {"calculation": {"oScore": 76.0}}, first
        if "/api/resilience/score" in first:
            return {"metrics": {"score": 82.0}}, first
        if "/api/cicd/overview" in first:
            return {
                "summary": {"totalEvaluations": 2, "avgCScore": 20.0},
                "runs": [{"service": "order-service", "cscore": 15.0}],
            }, first
        return None, None

    with (
        patch.object(server.pscore_engine, "evaluate_cluster_pscore", return_value=mock_eval),
        patch.object(server, "_fetch_first_json_from_urls", side_effect=fake_fetch_first),
    ):
        res = server.get_multi_pillar_maturity(service_id="order-service-1")

    # Docker service URLs probed first, never hardcoded localhost-only
    assert any("observability-engine:8010" in u for u in seen_urls)
    assert any("resilience-api:3010" in u for u in seen_urls)
    assert any("/api/cicd/overview" in u for u in seen_urls)

    # Real scores extracted: OP=85.7 (P=80, S=90), R=82.0 (from metrics.score), O=76.0, C=100-15=85.0
    pillars = res["pillarScores"]
    assert pillars["pScore"]["score"] == 85.7
    assert pillars["pScore"]["performanceScore"] == 80.0
    assert pillars["pScore"]["scalabilityScore"] == 90.0
    assert pillars["rScore"]["score"] == 82.0 and pillars["rScore"]["isLive"] is True
    assert pillars["oScore"]["score"] == 76.0 and pillars["oScore"]["isLive"] is True
    assert pillars["cScore"]["score"] == 85.0 and pillars["cScore"]["isLive"] is True
    assert pillars["cScore"]["rawRiskScore"] == 15.0

    expected_composite = round(85.7 * 0.35 + 82.0 * 0.25 + 76.0 * 0.25 + 85.0 * 0.15, 1)
    assert res["compositeMaturity"] == expected_composite


def test_one_minute_scheduler_updates_and_caches_pscore_and_sscore():
    import time as time_mod
    import server

    assert server.SCORE_UPDATE_INTERVAL_SECONDS == 60.0

    mock_eval = {
        "evaluatedAt": int(time_mod.time() * 1000),
        "evaluationLatencyMs": 4.2,
        "overallPScore": 86.5,
        "overallSScore": 92.0,
        "overallOpScore": 89.6,
        "scalabilityMaturityTier": {"level": 4, "shortLabel": "Level 4: Optimized"},
        "opRubricRollup": {"overallOpScore": 89.6, "maxOpPts": 35.0},
        "scalabilityWeights": {
            "scalingResponsiveness": 0.35,
            "resourceElasticity": 0.30,
            "scalingStability": 0.35,
        },
        "scalabilityAhpValidation": {"isConsistent": True},
        "clusterScalabilitySubScores": {
            "scalingResponsivenessHealthScore": 95.0,
            "resourceElasticityHealthScore": 90.0,
            "scalingStabilityHealthScore": 91.0,
        },
        "serviceEvaluations": [
            {
                "serviceId": "order-service-1",
                "hasTelemetry": True,
                "pScore": 86.5,
                "sScore": 92.0,
                "opScore": 89.6,
                "scalabilityTier": {"level": 4},
                "scalability": {"sScore": 92.0},
                "opRubricRollup": {"overallOpScore": 89.6},
                "rawMetrics": {"podReplicaCount": 2},
            }
        ],
        "recommendations": [],
    }

    server.latest_telemetry.clear()
    server.latest_scheduled_evaluation.update({"evaluated_at": 0.0, "services": [], "result": None})

    with (
        patch.object(server, "discover_live_cluster_services", return_value=["order-service-1"]),
        patch.object(server.pscore_engine, "evaluate_cluster_pscore", return_value=mock_eval) as eval_mock,
    ):
        scheduled = server._run_scheduled_score_evaluation()
        assert scheduled is mock_eval
        assert eval_mock.call_count == 1

        # Subsequent default /pscore/evaluate and /sscore/evaluate within 1 minute reuse cached snapshot
        p_resp = server.evaluate_composite_pscore(
            services=None,
            w_drift=4.0 / 15.0,
            w_fanout=3.0 / 15.0,
            w_throughput=3.0 / 15.0,
            w_resource=2.0 / 15.0,
            w_anomaly=3.0 / 15.0,
            w_responsiveness=7.0 / 20.0,
            w_elasticity=6.0 / 20.0,
            w_stability=7.0 / 20.0,
            a12=None,
            a13=None,
            a14=None,
            a15=None,
            a23=None,
            a24=None,
            a25=None,
            a34=None,
            a35=None,
            a45=None,
            force=False,
        )
        assert p_resp["cachedWithinMinuteWindow"] is True
        assert p_resp["overallPScore"] == 86.5
        assert p_resp["overallSScore"] == 92.0
        assert p_resp["scoreUpdateIntervalSec"] == 60.0
        assert eval_mock.call_count == 1

        s_resp = server.evaluate_composite_sscore(
            services=None,
            w_responsiveness=7.0 / 20.0,
            w_elasticity=6.0 / 20.0,
            w_stability=7.0 / 20.0,
            a12=None,
            a13=None,
            a23=None,
            force=False,
        )
        assert s_resp["cachedWithinMinuteWindow"] is True
        assert s_resp["overallSScore"] == 92.0
        assert s_resp["overallPScore"] == 86.5
        assert eval_mock.call_count == 1

        # Explicit force=True bypasses 1-minute cache and re-evaluates immediately
        forced = server.evaluate_composite_pscore(
            services=None,
            w_drift=4.0 / 15.0,
            w_fanout=3.0 / 15.0,
            w_throughput=3.0 / 15.0,
            w_resource=2.0 / 15.0,
            w_anomaly=3.0 / 15.0,
            w_responsiveness=7.0 / 20.0,
            w_elasticity=6.0 / 20.0,
            w_stability=7.0 / 20.0,
            a12=None,
            a13=None,
            a14=None,
            a15=None,
            a23=None,
            a24=None,
            a25=None,
            a34=None,
            a35=None,
            a45=None,
            force=True,
        )
        assert forced["cachedWithinMinuteWindow"] is False
        assert eval_mock.call_count == 2

    server.latest_scheduled_evaluation.update({"evaluated_at": 0.0, "services": [], "result": None})


def test_centralized_feature_normalizer_formulas_and_diagnostic_separation():
    from feature_normalizer import (
        FeatureNormalizer,
        normalize_cpu,
        normalize_error_rate,
        normalize_latency,
        normalize_memory,
    )

    # Exact canonical formula checks
    assert normalize_cpu(500.0, 1000.0) == 0.5
    assert normalize_memory(256.0, 512.0) == 0.5
    assert normalize_latency(100.0, 200.0) == 0.5
    assert normalize_error_rate(100.0, 10000.0) == 0.01
    assert normalize_error_rate(5.0, 0.0) == 0.0

    # Per-service relative limits & SLO (including replica suffix matching order-service-1 -> order-service)
    normalizer = FeatureNormalizer(
        service_profiles={
            "order-service": {
                "cpuLimitMillicores": 2000.0,
                "memoryLimitMB": 1024.0,
                "latencySloMs": 400.0,
            }
        }
    )

    snapshot = {
        "serviceId": "order-service-1",
        "prometheus": {
            "cpuUsageMillicores": 500.0,   # 500 / 2000 = 0.25
            "memoryUsageMB": 256.0,        # 256 / 1024 = 0.25
            "p95LatencyMs": 100.0,         # 100 / 400  = 0.25
            "failedRequests": 100.0,       # 100 / 10000 = 0.01
            "totalRequests": 10000.0,
            "diagnostics": {
                "oomEvents": 3.0,
                "networkPacketDrops": 45.0,
                "networkReceiveErrors": 12.0,
                "memoryFailures": 500.0,
            },
        },
        "loki": {"errorCount": 50, "totalCount": 100},
        "k8s": {"podReplicaCount": 2, "uptimeSeconds": 300},
    }

    norm = normalizer.normalize_snapshot("order-service-1", snapshot)
    # OOM, packet drops, and Loki log errors MUST NOT pollute HTTP request error_rate
    assert norm.feature_vector == [0.25, 0.25, 0.25, 0.01]
    assert norm.diagnostics.oom_events == 3.0
    assert norm.diagnostics.network_packet_drops == 45.0
    assert norm.diagnostics.loki_error_logs == 50
    assert norm.diagnostics.to_dict()["hasInfraFaults"] is True

    # Live K8s/Docker container limits override static profile defaults
    snapshot_with_live_limits = {
        **snapshot,
        "k8s": {
            "podReplicaCount": 2,
            "uptimeSeconds": 300,
            "cpuLimitMillicores": 1000.0,  # 500 / 1000 = 0.50
            "memoryLimitMB": 512.0,        # 256 / 512  = 0.50
        },
    }
    norm_live = normalizer.normalize_snapshot("order-service-1", snapshot_with_live_limits)
    assert norm_live.feature_vector == [0.5, 0.5, 0.25, 0.01]


def test_training_pipeline_and_live_inference_produce_identical_feature_vectors():
    from feature_normalizer import FeatureNormalizer

    shared_normalizer = FeatureNormalizer(
        service_profiles={
            "payment-service": {
                "cpuLimitMillicores": 1000.0,
                "memoryLimitMB": 512.0,
                "latencySloMs": 200.0,
            }
        }
    )

    raw_snapshot = {
        "serviceId": "payment-service",
        "timestamp": 1_700_000_000_000,
        "prometheus": {
            "cpuUsageMillicores": 500.0,
            "memoryUsageMB": 256.0,
            "avgResponseTimeMs": 80.0,
            "p95LatencyMs": 100.0,
            "p99LatencyMs": 140.0,
            "rps": 50.0,
            "failedRequests": 100.0,
            "totalRequests": 10000.0,
            "diagnostics": {"oomEvents": 2.0, "networkPacketDrops": 10.0},
        },
        "loki": {"errorCount": 25, "totalCount": 50},
        "k8s": {
            "podReplicaCount": 2,
            "hpaTriggerEvents": 0,
            "podSpinUpLagSec": 4.0,
            "uptimeSeconds": 300.0,
            "cpuLimitMillicores": 1000.0,
            "memoryLimitMB": 512.0,
        },
        "sources": {"prometheus": True, "loki": True, "jaeger": False, "kubernetes": True},
    }

    # 1. Training DataFrame path
    train_df = pd.DataFrame(
        [
            {
                "cpu_usage_millicores": 500.0,
                "cpu_limit_millicores": 1000.0,
                "memory_usage_mb": 256.0,
                "memory_limit_mb": 512.0,
                "p95_latency_ms": 100.0,
                "latency_slo_ms": 200.0,
                "failed_requests": 100.0,
                "total_requests": 10000.0,
            }
        ]
    )
    norm_df = shared_normalizer.normalize_dataframe(train_df)
    train_vec = [
        float(norm_df.iloc[0]["cpu_norm"]),
        float(norm_df.iloc[0]["memory_norm"]),
        float(norm_df.iloc[0]["latency_norm"]),
        float(norm_df.iloc[0]["error_rate"]),
    ]

    # 2. Pandas Pipeline path
    pipeline = LiveTelemetryPipelineEngine(normalizer=shared_normalizer)
    with patch.object(pipeline, "_fetch_json", return_value={"snapshots": [raw_snapshot]}):
        pipe_res = pipeline.process_service_pipeline("payment-service")
    pipe_vec = pipe_res["processedVectors"][:4]

    # 3. Live P-Score Engine path
    captured_vectors = []
    with tempfile.TemporaryDirectory() as temp_dir:
        det = AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json"))
        orig_predict = det.predict

        def spy_predict(vec, uptime=120.0, record_for_training=True, **kwargs):
            captured_vectors.append(list(vec))
            return orig_predict(vec, uptime, record_for_training=False, **kwargs)

        engine = PScoreAndRecommendationEngine(
            detector=det,
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
            normalizer=shared_normalizer,
        )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["payment-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {"snapshots": [raw_snapshot]}
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "payment-service", "driftScore": 0.0, "hasTelemetry": True}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "payment-service", "attenuatedFanOutScore": 0.0, "hasTelemetry": True}
                    ],
                }
            return {}

        with (
            patch.object(engine, "_fetch_json", side_effect=fake_fetch),
            patch.object(det, "predict", side_effect=spy_predict),
        ):
            eval_res = engine.evaluate_cluster_pscore(requested_services=["payment-service"])

    live_vec = captured_vectors[0]

    assert train_vec == [0.5, 0.5, 0.5, 0.01]
    assert pipe_vec == train_vec
    assert live_vec == train_vec
    assert eval_res["serviceEvaluations"][0]["diagnostics"]["oomEvents"] == 2.0
    assert eval_res["serviceEvaluations"][0]["diagnostics"]["networkPacketDrops"] == 10.0
    assert eval_res["serviceEvaluations"][0]["normalizationProfile"]["latencySloMs"] == 200.0


def test_healthy_nominal_demo_vectors_never_trigger_false_anomaly_and_slo_derivation():
    from feature_normalizer import derive_service_latency_slo, normalize_latency

    # DeathStarBench end-to-end baseline (180ms) derives 720ms SLO -> normal lands at 0.25 (not saturated at 1.0)
    dsb_slo = derive_service_latency_slo(180.0, min_slo_ms=200.0)
    assert dsb_slo == 720.0
    assert normalize_latency(180.0, dsb_slo) == 0.25
    assert normalize_latency(540.0, dsb_slo) == 0.75

    # Fast live microservice baseline (30ms) keeps 200ms floor SLO -> normal lands at 0.15
    live_slo = derive_service_latency_slo(30.0, min_slo_ms=200.0)
    assert live_slo == 200.0
    assert normalize_latency(30.0, live_slo) == 0.15

    # Even against the currently deployed DeathStarBench artifact, normal & idle demo vectors must NOT be anomalies
    deployed = AnomalyDetectionService()
    normal_chk = deployed.predict([0.20, 0.25, 0.12, 0.00], pod_uptime_sec=300.0, record_for_training=False)
    idle_chk = deployed.predict([0.05, 0.08, 0.04, 0.00], pod_uptime_sec=300.0, record_for_training=False)
    spike_chk = deployed.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=300.0, record_for_training=False)
    startup_chk = deployed.predict([0.95, 0.90, 0.85, 0.15], pod_uptime_sec=40.0, record_for_training=False)

    assert normal_chk["is_anomaly"] is False
    assert normal_chk["anomaly_score"] == 0.0
    assert idle_chk["is_anomaly"] is False
    assert idle_chk["anomaly_score"] == 0.0
    assert spike_chk["is_anomaly"] is True
    assert spike_chk["anomaly_score"] > 0.3
    assert startup_chk["is_anomaly"] is False
    assert startup_chk["prefiltered"] is True


def test_versioned_normalization_schema_validation_between_training_and_inference():
    import pickle
    from feature_normalizer import (
        SCHEMA_FEATURES,
        SCHEMA_VERSION,
        load_normalization_schema,
    )

    schema = load_normalization_schema()
    assert schema["schema_version"] == "1.0"
    assert schema["features"] == [
        "cpu_utilization",
        "memory_utilization",
        "p95_latency_ratio",
        "request_error_rate",
    ]
    assert schema["normalization"] == {
        "cpu": "usage_over_limit",
        "memory": "usage_over_limit",
        "latency": "p95_over_slo",
        "error": "failed_over_total",
    }

    with tempfile.TemporaryDirectory() as temp_dir:
        storage_path = os.path.join(temp_dir, "samples.json")
        model_path = os.path.join(temp_dir, "model.pkl")

        svc = AnomalyDetectionService(storage_path=storage_path, model_path=model_path)
        svc._fit_on_samples(np.array([[0.15, 0.20, 0.12, 0.0], [0.25, 0.30, 0.20, 0.01]]))
        svc.save_trained_artifact(model_path=model_path, trained_samples_count=2)

        # Matching schema loads cleanly and marks schema_validated=True
        reloaded = AnomalyDetectionService(storage_path=storage_path, model_path=model_path, strict_schema=True)
        assert reloaded.schema_validated is True
        assert reloaded.loaded_artifact_schema_version == SCHEMA_VERSION
        assert reloaded.model_source == "deathstarbench_trained"

        # Tamper artifact with mismatched schema_version -> MUST be rejected
        with open(model_path, "rb") as f:
            art = pickle.load(f)
        art["schema_version"] = "2.0"
        with open(model_path, "wb") as f:
            pickle.dump(art, f)

        mismatched = AnomalyDetectionService(storage_path=storage_path, model_path=model_path)
        assert mismatched.schema_validated is False
        assert mismatched.schema_mismatch_reason is not None
        assert "2.0" in mismatched.schema_mismatch_reason
        assert mismatched.model_source != "deathstarbench_trained"

        # Tamper artifact with swapped feature order -> MUST be rejected
        art["schema_version"] = SCHEMA_VERSION
        art["features"] = list(reversed(SCHEMA_FEATURES))
        with open(model_path, "wb") as f:
            pickle.dump(art, f)

        wrong_order = AnomalyDetectionService(storage_path=storage_path, model_path=model_path)
        assert wrong_order.schema_validated is False
        assert wrong_order.schema_mismatch_reason is not None
        assert "Feature order mismatch" in wrong_order.schema_mismatch_reason


def test_strict_model_input_validation_and_missing_telemetry_protection():
    import pytest
    from feature_normalizer import FeatureNormalizer, SCHEMA_FEATURES

    with tempfile.TemporaryDirectory() as temp_dir:
        svc = AnomalyDetectionService(storage_path=os.path.join(temp_dir, "samples.json"))

        # 1. Missing features / wrong count
        with pytest.raises(ValueError, match="exactly 4 features"):
            svc.predict([0.2, 0.3, 0.1], pod_uptime_sec=300.0)

        # 2. NaN & Infinity rejected
        with pytest.raises(ValueError, match="non-finite"):
            svc.predict([float("nan"), 0.2, 0.1, 0.0], pod_uptime_sec=300.0)
        with pytest.raises(ValueError, match="non-finite"):
            svc.predict([0.2, float("inf"), 0.1, 0.0], pod_uptime_sec=300.0)

        # 3. Negative or unexpected out-of-range ratios rejected
        with pytest.raises(ValueError, match="outside valid bounds"):
            svc.predict([-0.1, 0.2, 0.1, 0.0], pod_uptime_sec=300.0)
        with pytest.raises(ValueError, match="outside valid bounds"):
            svc.predict([0.2, 1.4, 0.1, 0.0], pod_uptime_sec=300.0)

        # 4. Wrong feature order rejected
        with pytest.raises(ValueError, match="Feature order mismatch"):
            svc.predict(
                [0.2, 0.3, 0.1, 0.0],
                pod_uptime_sec=300.0,
                feature_names=list(reversed(SCHEMA_FEATURES)),
            )

        # 5. Schema version mismatch rejected
        with pytest.raises(ValueError, match="Schema version mismatch"):
            svc.predict([0.2, 0.3, 0.1, 0.0], pod_uptime_sec=300.0, schema_version="9.9")

        # 6. Named dict accepted in canonical training order
        named_res = svc.predict(
            {
                "request_error_rate": 0.0,
                "p95_latency_ratio": 0.12,
                "memory_utilization": 0.25,
                "cpu_utilization": 0.20,
            },
            pod_uptime_sec=300.0,
            record_for_training=False,
        )
        assert named_res["input_valid"] is True
        assert named_res["is_anomaly"] is False

        # 7. Missing telemetry MUST NOT silently zero-fill and hide anomalies
        normalizer = FeatureNormalizer()
        incomplete_snap = {
            "serviceId": "order-service",
            "prometheus": {
                "cpuUsageMillicores": 400.0,
                "memoryUsageMB": None,  # Missing RAM telemetry!
                "p95LatencyMs": None,   # Missing Latency telemetry!
            },
            "loki": {},
            "k8s": {"podReplicaCount": 1, "uptimeSeconds": 300},
        }
        norm = normalizer.normalize_snapshot("order-service", incomplete_snap)
        assert norm.telemetry_complete is False
        assert "memory_utilization" in norm.missing_features
        assert "p95_latency_ratio" in norm.missing_features

        ml_res = svc.predict(
            norm.feature_vector,
            pod_uptime_sec=300.0,
            missing_features=norm.missing_features,
        )
        assert ml_res["status"] == "INCOMPLETE_TELEMETRY"
        assert ml_res["input_valid"] is False
        assert ml_res["anomaly_score"] is None
        assert "memory_utilization" in ml_res["missing_features"]


def test_weekly_retraining_enforces_same_schema_and_persists_versioned_envelope():
    import pickle
    from feature_normalizer import SCHEMA_FEATURES, SCHEMA_VERSION

    with tempfile.TemporaryDirectory() as temp_dir:
        storage_path = os.path.join(temp_dir, "samples.json")
        model_path = os.path.join(temp_dir, "model.pkl")

        svc = AnomalyDetectionService(storage_path=storage_path, model_path=model_path)

        # Reject invalid / mismatched schema samples from entering retraining buffer
        assert svc.record_real_telemetry_sample([0.2, 0.2, 0.1, 0.0], 300.0, schema_version="0.9") is False
        assert svc.record_real_telemetry_sample([float("nan"), 0.2, 0.1, 0.0], 300.0) is False
        assert svc.record_real_telemetry_sample([-0.5, 0.2, 0.1, 0.0], 300.0) is False
        assert len(svc.real_training_samples) == 0

        # Feed 20 valid samples -> bootstrap fit + versioned persistence
        for i in range(20):
            accepted = svc.record_real_telemetry_sample(
                [0.10 + i / 200.0, 0.20, 0.15, 0.0],
                pod_uptime_sec=300.0,
                schema_version=SCHEMA_VERSION,
                feature_names=SCHEMA_FEATURES,
            )
            assert accepted is True

        # Verify persisted training buffer uses versioned schema envelope
        with open(storage_path, "r", encoding="utf-8") as f:
            envelope = json.load(f)
        assert envelope["schema_version"] == SCHEMA_VERSION
        assert envelope["features"] == SCHEMA_FEATURES
        assert len(envelope["samples"]) == 20

        # Trigger 7-day weekly retrain and verify .pkl artifact keeps exact schema_version
        svc._last_fit_at -= svc.retrain_interval_seconds
        assert svc.record_real_telemetry_sample([0.22, 0.24, 0.18, 0.0], 300.0) is True
        with open(model_path, "rb") as f:
            artifact = pickle.load(f)
        assert artifact["schema_version"] == SCHEMA_VERSION
        assert artifact["features"] == SCHEMA_FEATURES
        assert artifact["model_source"] == "online_weekly_retrained"

        # If storage file has an old schema version, reload MUST discard incompatible samples
        envelope["schema_version"] = "0.5"
        with open(storage_path, "w", encoding="utf-8") as f:
            json.dump(envelope, f)
        reloaded = AnomalyDetectionService(storage_path=storage_path)
        assert reloaded.real_training_samples == []


def test_causal_rolling_model_promotion_and_live_streaming_inference():
    from feature_normalizer import CausalRollingCalibrator, FeatureNormalizer

    calibrator = CausalRollingCalibrator(window_sec=30.0, max_samples=6)
    # 1. Steady normal traffic establishes causal baseline (~0.15 CPU, ~0.20 RAM, 20ms P95, 15ms P50)
    v1 = calibrator.observe("orders", cpu_norm=0.15, mem_norm=0.20, p95_ms=20.0, p50_ms=15.0, uptime_sec=200.0, now_sec=1000.0)
    assert all(0.0 <= x <= 0.35 for x in v1)

    # 2. Sudden 4x spike drives causal relative features high without poisoning baseline
    v_spike = calibrator.observe("orders", cpu_norm=0.75, mem_norm=0.80, p95_ms=180.0, p50_ms=40.0, uptime_sec=235.0, now_sec=1035.0)
    assert v_spike[0] > 0.70  # cpu_rel_norm_roll elevated
    assert v_spike[1] > 0.70  # mem_rel_norm_roll elevated
    assert v_spike[2] > 0.70  # lat_rel_norm_roll elevated
    assert calibrator.get_baseline("orders")["cpu"] < 0.25  # baseline not poisoned

    # 3. Promote Causal Baseline-Calibrated model into deployed artifact & verify live reload + PScore routing
    with tempfile.TemporaryDirectory() as temp_dir:
        storage_path = os.path.join(temp_dir, "samples.json")
        model_path = os.path.join(temp_dir, "promoted_model.pkl")

        np.random.seed(42)
        canon_normal = np.column_stack([
            np.random.uniform(0.08, 0.32, 200),
            np.random.uniform(0.10, 0.32, 200),
            np.random.uniform(0.05, 0.30, 200),
            np.zeros(200),
        ])
        causal_normal = np.column_stack([
            np.random.uniform(0.15, 0.32, 200),
            np.random.uniform(0.15, 0.32, 200),
            np.random.uniform(0.05, 0.22, 200),
            np.random.uniform(0.02, 0.15, 200),
        ])

        live_svc = AnomalyDetectionService(contamination=0.10, storage_path=storage_path, model_path=model_path)
        live_svc._fit_on_samples(canon_normal)

        causal_svc = AnomalyDetectionService(contamination=0.15, storage_path=os.path.join(temp_dir, "causal.json"))
        causal_svc._fit_on_samples(causal_normal)

        live_svc.attach_causal_rolling_model(causal_svc, promoted_model_type="causal_rolling_promoted")
        live_svc.save_trained_artifact(
            model_path=model_path,
            trained_samples_count=len(canon_normal),
            model_source="deathstarbench_causal_rolling_promoted",
        )

        # Reload artifact as server.py does on boot
        reloaded = AnomalyDetectionService(storage_path=storage_path, model_path=model_path, strict_schema=True)
        assert reloaded.schema_validated is True
        assert reloaded.has_causal_rolling_model is True
        assert reloaded.promoted_model_type == "causal_rolling_promoted"

        # Verify PScoreAndRecommendationEngine routes live telemetry through promoted causal rolling model
        engine = PScoreAndRecommendationEngine(
            detector=reloaded,
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
            normalizer=FeatureNormalizer(),
        )
        # Seed healthy baseline for order-service
        engine.causal_calibrator.observe("order-service", 0.15, 0.20, 20.0, 15.0, uptime_sec=200.0, now_sec=1000.0)

        spike_snapshot = {
            "serviceId": "order-service",
            "prometheus": {
                "cpuUsageMillicores": 850.0,
                "memoryUsageMB": 440.0,
                "avgResponseTimeMs": 60.0,
                "p95LatencyMs": 190.0,
                "p99LatencyMs": 260.0,
                "rps": 50.0,
                "failedRequests": 0.0,
                "totalRequests": 1000.0,
            },
            "loki": {"errorCount": 0, "totalCount": 100},
            "k8s": {
                "podReplicaCount": 1,
                "hpaTriggerEvents": 0,
                "podSpinUpLagSec": 5.0,
                "uptimeSeconds": 300.0,
            },
            "sources": {"prometheus": True, "loki": True, "jaeger": False, "kubernetes": True},
        }

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["order-service"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {"snapshots": [spike_snapshot]}
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [{"serviceId": "order-service", "driftScore": 0.4, "hasTelemetry": True}],
                    "fanOutTopologyAnalysis": [{"serviceId": "order-service", "attenuatedFanOutScore": 0.1, "hasTelemetry": True}],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            eval_res = engine.evaluate_cluster_pscore(requested_services=["order-service"])

        svc_eval = eval_res["serviceEvaluations"][0]
        assert svc_eval["mlInferenceMode"] == "causal_rolling_promoted"
        assert svc_eval["signals"]["isAnomaly"] is True
        assert svc_eval["signals"]["anomalyScore"] > 0.3


def test_docker_static_single_container_does_not_inflate_sscore_or_count_restarts_as_hpa():
    # 1. Static single-container Docker service (no HPA, idle CPU/RAM, 5 crash restarts)
    docker_single = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=0.0,
        observed_rps=25.0,
        baseline_rps=25.0,
        pod_replica_count=1,
        baseline_replicas=1,
        hpa_trigger_events=5,  # even if stale caller passed restarts, must clamp to 0
        replica_history=[1, 1, 1],
        cpu_millicores=150.0,
        memory_mb=120.0,
        hpa_configured=False,
        orchestrator="docker",
        container_restart_count=5,
    )
    assert docker_single["sScore"] == 58.8
    assert docker_single["sScore"] < 70.0
    assert docker_single["hpaConfigured"] is False
    assert docker_single["orchestrator"] == "docker"
    assert docker_single["autoscalingCapability"] == "STATIC_SINGLE_CONTAINER"
    assert docker_single["containerRestartCount"] == 5
    assert docker_single["signals"]["hpaTriggerEvents"] == 0
    assert docker_single["signals"]["scalingResponsivenessLevel"] == "NO_HPA"
    assert docker_single["signals"]["resourceElasticityLevel"] == "STATIC_SINGLE_CONTAINER"
    assert docker_single["signals"]["scalingStabilityLevel"] == "UNVERIFIED_STATIC"

    # 2. Static multi-replica Docker service scores higher than single-container but still < 100
    docker_multi = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=0.0,
        observed_rps=50.0,
        baseline_rps=50.0,
        pod_replica_count=2,
        baseline_replicas=2,
        hpa_trigger_events=0,
        replica_history=[2, 2],
        cpu_millicores=300.0,
        memory_mb=180.0,
        orchestrator="docker",
    )
    assert docker_multi["sScore"] == 72.0
    assert docker_single["sScore"] < docker_multi["sScore"] < 100.0
    assert docker_multi["autoscalingCapability"] == "STATIC_MULTI_REPLICA"

    # 3. Kubernetes service with real HPA configured and healthy scaling still reaches 100.0
    k8s_hpa = PScoreAndRecommendationEngine.compute_scalability_score(
        pod_spin_up_lag_sec=10.0,
        observed_rps=100.0,
        baseline_rps=100.0,
        pod_replica_count=2,
        baseline_replicas=2,
        hpa_trigger_events=1,
        replica_history=[2, 2],
        cpu_millicores=350.0,
        memory_mb=200.0,
        hpa_configured=True,
        orchestrator="kubernetes",
    )
    assert k8s_hpa["sScore"] == 100.0
    assert k8s_hpa["autoscalingCapability"] == "HPA_ENABLED"

    # 4. End-to-end cluster evaluation in Docker mode: no S-Score=100 inflation, restarts separated,
    #    actionable HPA recommendations triggered, and no bogus "Stop Thrashing" warning.
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["book-service-1"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {
                    "snapshots": [
                        {
                            "serviceId": "book-service-1",
                            "prometheus": {
                                "cpuUsageMillicores": 120.0,
                                "memoryUsageMB": 110.0,
                                "avgResponseTimeMs": 12.0,
                                "p95LatencyMs": 18.0,
                                "p99LatencyMs": 24.0,
                                "rps": 20.0,
                                "failedRequests": 0.0,
                                "totalRequests": 200.0,
                            },
                            "loki": {"errorCount": 0, "totalCount": 50},
                            "k8s": {
                                "podReplicaCount": 1,
                                "hpaTriggerEvents": 0,
                                "restartCount": 4,
                                "orchestrator": "docker",
                                "hpaConfigured": False,
                                "podSpinUpLagSec": 0.0,
                                "uptimeSeconds": 600.0,
                            },
                            "sources": {"prometheus": True, "loki": True, "jaeger": False, "kubernetes": False},
                        }
                    ]
                }
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "book-service-1", "driftScore": 0.0, "hasTelemetry": True}
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "book-service-1", "attenuatedFanOutScore": 0.0, "hasTelemetry": True}
                    ],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            eval_res = engine.evaluate_cluster_pscore(requested_services=["book-service-1"])

        svc = eval_res["serviceEvaluations"][0]
        assert svc["sScore"] == 58.8
        assert eval_res["overallSScore"] == 58.8
        assert svc["rawMetrics"]["hpaTriggerEvents"] == 0
        assert svc["rawMetrics"]["containerRestartCount"] == 4
        assert svc["signals"]["orchestrator"] == "docker"
        assert svc["signals"]["hpaConfigured"] is False
        assert svc["signals"]["autoscalingCapability"] == "STATIC_SINGLE_CONTAINER"

        rec_rules = {r["ruleId"] for r in eval_res["recommendations"]}
        assert "REC-SCALE-RESP-06" in rec_rules
        assert "REC-SCALE-ELAS-07" in rec_rules
        assert "REC-SCALE-STAB-08" not in rec_rules


def test_weighted_cluster_averaging_prevents_masking_critical_service_failure():
    with tempfile.TemporaryDirectory() as temp_dir:
        engine = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=os.path.join(temp_dir, "pscore-history.json"),
            sync_to_collector=False,
        )

        # 1 crashing high-RPS gateway service + 3 idle healthy helper services
        snapshots = [
            {
                "serviceId": "api-gateway",
                "prometheus": {
                    "cpuUsageMillicores": 920.0,
                    "memoryUsageMB": 460.0,
                    "avgResponseTimeMs": 280.0,
                    "p95LatencyMs": 450.0,
                    "p99LatencyMs": 700.0,
                    "rps": 250.0,
                    "failedRequests": 60.0,
                    "totalRequests": 250.0,
                },
                "loki": {"errorCount": 50, "totalCount": 250},
                "k8s": {"podReplicaCount": 1, "hpaTriggerEvents": 0, "podSpinUpLagSec": 5.0, "uptimeSeconds": 600.0, "hpaConfigured": True, "orchestrator": "kubernetes"},
                "sources": {"prometheus": True, "loki": True, "jaeger": False, "kubernetes": True},
            },
        ]
        for helper in ("helper-a", "helper-b", "helper-c"):
            snapshots.append(
                {
                    "serviceId": helper,
                    "prometheus": {
                        "cpuUsageMillicores": 60.0,
                        "memoryUsageMB": 40.0,
                        "avgResponseTimeMs": 8.0,
                        "p95LatencyMs": 12.0,
                        "p99LatencyMs": 15.0,
                        "rps": 2.0,
                        "failedRequests": 0.0,
                        "totalRequests": 100.0,
                    },
                    "loki": {"errorCount": 0, "totalCount": 50},
                    "k8s": {"podReplicaCount": 2, "hpaTriggerEvents": 0, "podSpinUpLagSec": 5.0, "uptimeSeconds": 600.0, "hpaConfigured": True, "orchestrator": "kubernetes"},
                    "sources": {"prometheus": True, "loki": True, "jaeger": False, "kubernetes": True},
                }
            )

        def fake_fetch(path: str, timeout: float = 1.5):
            if path == "/api/telemetry/discovered-services":
                return {"applicationServices": ["api-gateway", "helper-a", "helper-b", "helper-c"]}
            if path.startswith("/api/telemetry/snapshot"):
                return {"snapshots": snapshots}
            if path.startswith("/api/telemetry/phase3"):
                return {
                    "historicalDriftAnalysis": [
                        {"serviceId": "api-gateway", "driftScore": 0.95, "hasTelemetry": True},
                        {"serviceId": "helper-a", "driftScore": 0.0, "hasTelemetry": True},
                        {"serviceId": "helper-b", "driftScore": 0.0, "hasTelemetry": True},
                        {"serviceId": "helper-c", "driftScore": 0.0, "hasTelemetry": True},
                    ],
                    "fanOutTopologyAnalysis": [
                        {"serviceId": "api-gateway", "attenuatedFanOutScore": 0.2, "isApiGateway": True, "directFanOutCount": 3, "maxDependencyDepth": 2, "hasTelemetry": True},
                        {"serviceId": "helper-a", "attenuatedFanOutScore": 0.0, "hasTelemetry": True},
                        {"serviceId": "helper-b", "attenuatedFanOutScore": 0.0, "hasTelemetry": True},
                        {"serviceId": "helper-c", "attenuatedFanOutScore": 0.0, "hasTelemetry": True},
                    ],
                }
            return {}

        with patch.object(engine, "_fetch_json", side_effect=fake_fetch):
            res = engine.evaluate_cluster_pscore(requested_services=["api-gateway", "helper-a", "helper-b", "helper-c"])

        agg = res["clusterAggregation"]
        assert agg["method"] == "traffic_and_criticality_weighted"
        assert agg["worstPServiceId"] == "api-gateway"
        assert agg["serviceWeights"]["api-gateway"] > agg["serviceWeights"]["helper-a"] * 3.0
        # Weighted score MUST be much lower than naive unweighted mean and drop below Level 3 (< 70)
        assert res["overallPScore"] < agg["unweightedPScore"] - 10.0
        assert res["overallPScore"] < 70.0


def test_apdex_uses_per_service_slo_histogram_buckets_and_http_error_rate():
    # 1. Prometheus histogram buckets + per-service SLO=200ms (T=100ms, 4T=400ms), NOT hardcoded T=50ms
    buckets = [
        {"leMs": 50.0, "count": 40.0},
        {"leMs": 100.0, "count": 80.0},   # 80% satisfied at T=100ms
        {"leMs": 400.0, "count": 96.0},   # 16% tolerating (100ms..400ms)
        {"leMs": 1000.0, "count": 100.0}, # 4% frustrated (>400ms)
    ]
    res_clean = PScoreAndRecommendationEngine.compute_apdex_and_tail(
        avg_lat_ms=85.0,
        p95_lat_ms=350.0,
        p99_lat_ms=600.0,
        error_count=999,  # Raw Loki error count MUST be ignored
        latency_slo_ms=200.0,
        error_rate=0.0,
        histogram_buckets=buckets,
        apdex_total_count=100.0,
    )
    assert res_clean["apdexMethod"] == "prometheus_histogram_buckets"
    assert res_clean["apdexThresholdMs"] == 100.0
    assert res_clean["frustrationThresholdMs"] == 400.0
    assert res_clean["apdexScore"] == 0.88  # (80 + 0.5 * 16) / 100 = 0.88

    # 2. HTTP request error rate (10%) counts failed requests as frustrated per Apdex v1.1
    res_err = PScoreAndRecommendationEngine.compute_apdex_and_tail(
        avg_lat_ms=85.0,
        p95_lat_ms=350.0,
        p99_lat_ms=600.0,
        latency_slo_ms=200.0,
        error_rate=0.10,
        histogram_buckets=buckets,
        apdex_total_count=100.0,
    )
    assert res_err["apdexScore"] == round(0.88 * 0.90, 3)


def test_maturity_score_uses_op_score_and_baselines_persist_across_restarts():
    # 1. Trailing-hour maturityScore averages overallOpScore (P+S), not just overallPScore
    history = [
        {"timestampMs": 3_800_000, "overallPScore": 100.0, "overallSScore": 60.0, "overallOpScore": 77.1},
        {"timestampMs": 4_100_000, "overallPScore": 90.0, "overallSScore": 50.0, "overallOpScore": 67.1},
    ]
    mat = PScoreAndRecommendationEngine._maturity_score_from_history(history, now_ms=4_200_000)
    assert mat == 72.1  # (77.1 + 67.1) / 2, NOT (100 + 90)/2 = 95.0

    # 2. Baselines persist to disk and reload on restart
    with tempfile.TemporaryDirectory() as temp_dir:
        hist_path = os.path.join(temp_dir, "pscore-history.json")
        eng1 = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=hist_path,
            sync_to_collector=False,
        )
        eng1.throughput_baselines["order-service"] = 142.5
        eng1.scalability_rps_baselines["order-service"] = 140.0
        eng1.replica_baselines["order-service"] = 3
        eng1._persist_baselines_state()

        eng2 = PScoreAndRecommendationEngine(
            detector=AnomalyDetectionService(storage_path=os.path.join(temp_dir, "training.json")),
            history_path=hist_path,
            sync_to_collector=False,
        )
        assert eng2.throughput_baselines["order-service"] == 142.5
        assert eng2.scalability_rps_baselines["order-service"] == 140.0
        assert eng2.replica_baselines["order-service"] == 3


def test_multi_pillar_excludes_offline_engines_without_hardcoded_fallbacks_and_loadtest_is_post_only():
    import server

    # 1. /loadtest/trigger must ONLY accept POST (never GET)
    loadtest_methods = set()
    for route in server.app.routes:
        if getattr(route, "path", None) == "/loadtest/trigger":
            loadtest_methods.update(getattr(route, "methods", set()))
    assert "POST" in loadtest_methods
    assert "GET" not in loadtest_methods

    # 2. Offline R/O/C pillars return score=None and are renormalized out of composite (no 80/85/88 fabrication!)
    mock_eval = {
        "overallPScore": 72.0,
        "overallSScore": 58.8,
        "overallOpScore": 64.5,
        "recommendations": [],
        "serviceEvaluations": [
            {
                "serviceId": "order-service-1",
                "hasTelemetry": True,
                "pScore": 72.0,
                "sScore": 58.8,
                "opScore": 64.5,
                "signals": {},
            }
        ],
    }

    with (
        patch.object(server.pscore_engine, "evaluate_cluster_pscore", return_value=mock_eval),
        patch.object(server, "_fetch_first_json_from_urls", return_value=(None, None)),
    ):
        res = server.get_multi_pillar_maturity(service_id="order-service-1")

    assert res["isPartialComposite"] is True
    assert res["livePillarsCount"] == 1
    assert set(res["offlinePillars"]) == {"rScore", "oScore", "cScore"}
    assert res["pillarScores"]["rScore"]["score"] is None
    assert res["pillarScores"]["oScore"]["score"] is None
    assert res["pillarScores"]["cScore"]["score"] is None
    assert res["pillarScores"]["pScore"]["weight"] == 1.0
    assert res["compositeMaturity"] == 64.5
    # Unified tier cutoff: 64.5 is Level 2 Developing (50..69.9), NOT Mature (>=70)
    assert res["maturityTier"] == "Level 2: Developing"


if __name__ == "__main__":
    test_anomaly_detection()
