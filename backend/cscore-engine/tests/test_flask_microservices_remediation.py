"""Regression tests for flask-microservices-api PR #1 root-cause fixes (Fixes A-D)."""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import MODEL_FEATURES, THRESHOLD
from app.core.provenance import RepoScanCache
from app.github.checks import classify_check_outcome
from app.phases import phase2, phase3
from app.services import pipeline


def test_fix_a_root_openapi_discovery_scoping_and_priority(monkeypatch):
    shared_spec = (
        "openapi: 3.0.3\n"
        "info:\n  title: Microservices API\n  version: '1.0'\n"
        "paths:\n"
        "  /orders:\n"
        "    get:\n      tags: [orders]\n      responses:\n        '200':\n          description: ok\n"
        "  /users:\n"
        "    get:\n      tags: [users]\n      responses:\n        '200':\n          description: ok\n"
    )
    files = {
        ("docs/openapi.yaml", "main"): shared_spec,
        ("docs/openapi.yaml", "2082fb809775ba261f6b15a0fc31beaf55e66889"): shared_spec,
    }
    monkeypatch.setattr(phase2, "fetch_file", lambda inst, fn, path, ref: files.get((path, ref)))
    cache = RepoScanCache()

    # 1. Shared root spec scopes /orders to services/order_service
    res_order = phase2._discover_openapi_specs(
        1, "tharangajw/flask-microservices-api", "services/order_service",
        "main", "2082fb809775ba261f6b15a0fc31beaf55e66889", scan_cache=cache,
    )
    assert res_order["status"] == "available"
    assert res_order["selected_path"] == "docs/openapi.yaml"
    assert res_order["scope"] == "root_shared_scoped"
    assert "/orders" in res_order["new_text"]
    assert "/users" not in res_order["new_text"]

    # 2. Unrelated service (billing) must NOT match /orders or /users
    res_billing = phase2._discover_openapi_specs(
        1, "tharangajw/flask-microservices-api", "services/billing_service",
        "main", "2082fb809775ba261f6b15a0fc31beaf55e66889", scan_cache=cache,
    )
    assert res_billing["status"] == "missing"

    # 3. Service-local spec takes priority over root docs/openapi.yaml
    files[("services/order_service/openapi.yaml", "main")] = "openapi: 3.0.0\npaths:\n  /local:\n    get:\n      responses:\n        '200':\n          description: ok\n"
    files[("services/order_service/openapi.yaml", "2082fb809775ba261f6b15a0fc31beaf55e66889")] = files[("services/order_service/openapi.yaml", "main")]
    res_local = phase2._discover_openapi_specs(
        1, "tharangajw/flask-microservices-api", "services/order_service",
        "main", "2082fb809775ba261f6b15a0fc31beaf55e66889",
    )
    assert res_local["selected_path"] == "services/order_service/openapi.yaml"
    assert res_local["scope"] == "service_local"


def test_fix_b_docker_daemon_unavailable_vs_genuine_build_failure(monkeypatch, tmp_path):
    svc_dir = tmp_path / "order_service"
    svc_dir.mkdir()
    (svc_dir / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")

    monkeypatch.setattr(phase3.shutil, "which", lambda cmd: "C:/Program Files/Docker/docker.exe" if cmd == "docker" else None)

    # 1. Docker Desktop Linux Engine pipe down -> returns None (unavailable, NOT execution_failed)
    def fake_daemon_down(cmd, **kw):
        if cmd[:2] == ["docker", "info"]:
            return subprocess.CompletedProcess(
                cmd, 1, "", "error during connect: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified."
            )
        raise AssertionError(f"Unexpected docker command when daemon down: {cmd}")

    monkeypatch.setattr(phase3.subprocess, "run", fake_daemon_down)
    assert phase3._run_docker_ephemeral_sandbox(str(svc_dir), "services/order_service", 1) is None

    # 2. Docker daemon IS running, but docker build fails -> genuine execution_failed
    def fake_build_fail(cmd, **kw):
        if cmd[:2] == ["docker", "info"]:
            return subprocess.CompletedProcess(cmd, 0, "Server Version: 26.0", "")
        if cmd[:2] == ["docker", "build"]:
            return subprocess.CompletedProcess(cmd, 1, "", "ERROR: failed to solve: SyntaxError in Dockerfile")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(phase3.subprocess, "run", fake_build_fail)
    res_fail = phase3._run_docker_ephemeral_sandbox(str(svc_dir), "services/order_service", 1)
    assert res_fail is not None
    assert res_fail["status"] == "execution_failed"


def test_fix_c_python_run_py_local_process_probe(tmp_path):
    svc_dir = tmp_path / "order_service"
    svc_dir.mkdir()
    (svc_dir / "run.py").write_text(
        "import os\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        self.send_response(200)\n"
        "        self.end_headers()\n"
        "        self.wfile.write(b'ok')\n"
        "    def log_message(self, *args): pass\n"
        "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n",
        encoding="utf-8",
    )
    res = phase3._run_local_process_sandbox(str(svc_dir), "services/order_service")
    assert res is not None
    assert res["evidence_source"] == "local_process_probe"
    assert res["probe_error_rate_pct"] == 0.0
    assert res["route_coverage"]["tested"] >= 1
    mapped = phase3.map_telemetry_to_phase3_features(res)
    assert mapped["feature_provenance"]["error_rate_pct"]["source"] == "probe_derived"
    assert mapped["feature_provenance"]["pod_restarts"]["status"] == "unavailable"
    assert mapped["feature_provenance"]["max_call_depth"]["status"] == "unavailable"


def test_fix_d_compose_build_context_mapping_for_nested_services(monkeypatch):
    compose_yml = (
        "services:\n"
        "  order_service:\n"
        "    build: ./services/order_service\n"
        "  user_service:\n"
        "    build:\n"
        "      context: ./services/user_service\n"
        "    depends_on:\n"
        "      - order_service\n"
    )
    monkeypatch.setattr(phase2, "fetch_file", lambda inst, fn, path, ref: compose_yml if path == "docker-compose.yml" else None)
    dep_res = phase2.discover_dependencies_detailed(1, "tharangajw/flask-microservices-api", None, ref="main", persist=False)
    assert dep_res["status"] == "complete"
    assert dep_res["edges"] == [{
        "consumer": "services/user_service",
        "provider": "services/order_service",
        "evidence_type": "declared",
        "evidence_types": ["declared"],
    }]


def test_flask_microservices_pr1_reconstruction_honest_incomplete(monkeypatch, tmp_path):
    # Reconstruct PR #1 (HEAD 2082fb809775ba261f6b15a0fc31beaf55e66889) with docs/openapi.yaml + compose + run.py
    head_sha = "2082fb809775ba261f6b15a0fc31beaf55e66889"
    shared_spec = (
        "openapi: 3.0.3\ninfo:\n  title: Flask API\n  version: '1.0'\npaths:\n"
        "  /orders:\n    get:\n      tags: [orders]\n      responses:\n        '200':\n          description: ok\n"
    )
    compose_yml = (
        "services:\n"
        "  order_service:\n    build: ./services/order_service\n"
        "  user_service:\n    build: ./services/user_service\n    depends_on:\n      - order_service\n"
    )
    files = {
        ("docs/openapi.yaml", "main"): shared_spec,
        ("docs/openapi.yaml", head_sha): shared_spec,
        ("docker-compose.yml", head_sha): compose_yml,
    }
    monkeypatch.setattr(phase2, "fetch_file", lambda inst, fn, path, ref: files.get((path, ref)))
    cache = RepoScanCache()

    p2 = phase2.get_phase2_features(
        1, "tharangajw/flask-microservices-api", "services/order_service",
        None, "main", head_sha, base_sha="main", scan_cache=cache,
    )
    assert p2["spec_status"] == "no_breaking_changes"
    assert p2["selected_spec_path"] == "docs/openapi.yaml"
    assert p2["downstream_count"] == 1
    assert p2["downstream_services"] == ["services/user_service"]
    assert p2["blast_radius_evidence_complete"] is True

    # Without OTel traces / K8s pod_restarts, Phase 3 remains incomplete -> INCOMPLETE + failure
    p1 = {"commit_freq": 3, "co_deploy_rate": 0.0, "coupling_index": 0.0, "ml_coupling_index": 0.0, "evidence": {"history_status": "complete", "history_complete": True}}
    eval_res = pipeline.evaluate_service_risk(
        p1, p2,
        {k: 0 for k in MODEL_FEATURES},
        evidence_complete=False,
        execution_failed=False,
    )
    assert eval_res["decision"] == "INCOMPLETE"
    assert eval_res["threshold"] == THRESHOLD
    assert classify_check_outcome(eval_res)[0] == "failure"
