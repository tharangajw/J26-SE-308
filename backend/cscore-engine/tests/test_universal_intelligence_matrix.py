"""Stage 4 universal intelligence matrix: PHP/Ruby/Rust, gRPC/GraphQL, K8s DNS-1123, and dispatch policy."""
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import MODEL_FEATURES, THRESHOLD
from app.core.provenance import RepoScanCache
from app.phases import discovery, phase2
from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY
from app.services import pipeline
from phase3_sandbox import runner_phase3 as sb_rp3


def test_php_ruby_rust_adapters_detection_and_routes():
    # PHP / Laravel
    php_paths = ["composer.json", "artisan", "routes/api.php"]
    php_match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(php_paths)
    assert php_match.adapter_id == "php_web"
    php_inv = DEFAULT_ADAPTER_REGISTRY.get_adapter("php_web").extract_routes({
        "routes/api.php": "Route::get('/orders', fn); Route::post('/orders', fn);"
    })
    assert php_inv.route_count == 2

    # Ruby / Rails
    rb_paths = ["Gemfile", "config.ru", "app.rb"]
    rb_match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(rb_paths)
    assert rb_match.adapter_id == "ruby_web"
    rb_inv = DEFAULT_ADAPTER_REGISTRY.get_adapter("ruby_web").extract_routes({
        "app.rb": "get '/items' do\nend\ndelete '/items/:id' do\nend\n"
    })
    assert rb_inv.route_count == 2

    # Rust / Actix-Axum
    rs_paths = ["Cargo.toml", "src/main.rs"]
    rs_match = DEFAULT_ADAPTER_REGISTRY.detect_adapter(rs_paths)
    assert rs_match.adapter_id == "rust_web"
    rs_inv = DEFAULT_ADAPTER_REGISTRY.get_adapter("rust_web").extract_routes({
        "src/main.rs": '#[get("/shipments")]\nasync fn list() {}\nRouter::new().route("/health", get(health));'
    })
    assert rs_inv.route_count == 2


def test_grpc_proto_and_graphql_contract_extraction_in_phase2(monkeypatch):
    trees = {
        "base": ["orders/go.mod", "orders/proto/orders.proto", "orders/schema.graphql"],
        "head": ["orders/go.mod", "orders/proto/orders.proto", "orders/schema.graphql"],
    }
    files = {
        "base": {
            "orders/go.mod": "module orders\n",
            "orders/proto/orders.proto": "service OrderSvc {\n  rpc GetOrder (Req) returns (Resp);\n  rpc DeleteOrder (Req) returns (Resp);\n}\n",
            "orders/schema.graphql": "type Query {\n  orders: [Order]\n}\ntype Mutation {\n  cancelOrder(id: ID!): Boolean\n}\n",
        },
        "head": {
            "orders/go.mod": "module orders\n",
            "orders/proto/orders.proto": "service OrderSvc {\n  rpc GetOrder (Req) returns (Resp);\n}\n",
            "orders/schema.graphql": "type Query {\n  orders: [Order]\n}\n",
        },
    }
    monkeypatch.setattr("app.github.client.gh_get", lambda inst, path, params=None: {
        "tree": [{"type": "blob", "path": p} for p in trees.get(path.split("/git/trees/")[-1].split("?")[0], [])],
        "truncated": False,
    })
    monkeypatch.setattr(phase2, "fetch_file", lambda inst, fn, path, ref: files.get(ref, {}).get(path))

    p2 = phase2.get_phase2_features(1, "org/repo", "orders", None, "main", "head", base_sha="base", scan_cache=RepoScanCache())
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 2  # removed GRPC /OrderSvc/DeleteOrder + removed GRAPHQL /Mutation/cancelOrder


def test_k8s_dns_1123_sanitization_and_manifest_consistency():
    rfc1123_re = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
    for raw in ("services/order_service", "A" * 80, "services/user_service"):
        sanitized = sb_rp3.sanitize_k8s_name(raw)
        assert len(sanitized) <= 63
        assert rfc1123_re.match(sanitized), f"Invalid DNS-1123 label: {sanitized}"

    # Deterministic and collision-resistant
    assert sb_rp3.sanitize_k8s_name("services/order_service") == sb_rp3.sanitize_k8s_name("services/order_service")
    assert sb_rp3.sanitize_k8s_name("services/order_service") != sb_rp3.sanitize_k8s_name("services-order-service")

    manifest = sb_rp3._build_controlled_k8s_manifests(
        "cscore-ns", "services/order_service", "cscore-test:1", 5002, readiness_path="/health", is_java=False
    )
    k8s_name = sb_rp3.sanitize_k8s_name("services/order_service")
    assert f"name: {k8s_name}" in manifest
    assert f"app: {k8s_name}" in manifest
    assert 'value: "services/order_service"' in manifest  # OTEL_SERVICE_NAME preserved
    assert 'value: "0.0.0.0"' in manifest  # HOST=0.0.0.0 injected


def test_kubectl_apply_failure_still_finalizes_evidence(monkeypatch, tmp_path):
    svc_dir = tmp_path / "services" / "order_service"
    svc_dir.mkdir(parents=True)
    (svc_dir / "requirements.txt").write_text("flask==3.0.3\n", encoding="utf-8")
    (svc_dir / "run.py").write_text("print('hi')\n", encoding="utf-8")

    monkeypatch.setattr(sb_rp3, "verify_checked_out_sha", lambda *a, **kw: (True, "a" * 40))
    monkeypatch.setattr(sb_rp3, "build_paketo_image", lambda *a, **kw: (True, None))
    monkeypatch.setattr(sb_rp3.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("kubectl", "kind") else None)
    monkeypatch.setattr(sb_rp3, "_emit_progress", lambda *a, **kw: None)

    def fake_run(cmd, **kw):
        if cmd[:2] == ["kubectl", "apply"]:
            return subprocess.CompletedProcess(cmd, 1, "", "The Deployment is invalid")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sb_rp3.subprocess, "run", fake_run)
    ev = sb_rp3.run_runner_phase3(
        job_id="job-k8s-fail",
        external_repo="tharangajw/flask-microservices-api",
        pr_number=1,
        expected_sha="a" * 40,
        workflow_run_id=999,
        service_name="services/order_service",
        repo_dir=tmp_path,
    )
    assert ev["build_status"] == "succeeded"
    assert ev["runtime_status"] == "execution_failed"
    assert any("kubectl_apply_failed" in r for r in ev["missing_evidence_reasons"])
    assert ev["timestamps"]["completed_at"] is not None


def test_smart_dispatch_skips_generic_and_prevents_duplicates(monkeypatch):
    monkeypatch.setattr(pipeline, "RUNNER_PHASE3_ENABLED", True)
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {
        "commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.0,
        "evidence": {"history_status": "complete", "history_complete": True},
    })
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [],
        "downstream_services": [], "spec_status": "no_breaking_changes", "blast_radius_evidence_complete": True,
    })
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "unavailable", "evidence_complete": False,
        "features": {"max_call_depth": None, "sync_call_count": None, "error_rate_pct": None, "pod_restarts": None},
        "normalized_spans": [], "prometheus_metrics": {},
    })
    dispatched = []
    monkeypatch.setattr("app.phases.runner_phase3.dispatch_central_runner_workflow", lambda **kw: dispatched.append(kw) or (True, None))
    monkeypatch.setattr(pipeline.db, "create_runner_job", lambda **kw: None)
    monkeypatch.setattr(pipeline.db, "update_runner_job", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.db, "get_runner_jobs_by_batch", lambda bid: [])

    # 1. Generic target -> skipped, no pointless workflow dispatch
    res_gen, _, _ = pipeline.analyze_service(
        {"id": 1}, "org/repo", 1, 1, "custom", "main", "a" * 40,
        discovery={"confirmed_services": ["custom"], "detected_adapters": {"custom": {"adapter_id": "generic"}}},
        batch_id="b-1",
    )
    assert res_gen["runner_dispatched"] is False
    assert res_gen["runner_dispatch_skipped_reason"] == "no_supported_runtime_target"
    assert dispatched == []

    # 2. Duplicate job in same batch -> skipped
    monkeypatch.setattr(pipeline.db, "get_runner_jobs_by_batch", lambda bid: [{"service_name": "orders"}])
    res_dup, _, _ = pipeline.analyze_service(
        {"id": 1}, "org/repo", 1, 1, "orders", "main", "a" * 40,
        discovery={"confirmed_services": ["orders"], "detected_adapters": {"orders": {"adapter_id": "python_web"}}},
        batch_id="b-1",
    )
    assert res_dup["runner_dispatched"] is False
    assert dispatched == []
