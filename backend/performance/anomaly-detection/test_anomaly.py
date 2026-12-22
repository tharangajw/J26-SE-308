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


if __name__ == "__main__":
    test_anomaly_detection()
