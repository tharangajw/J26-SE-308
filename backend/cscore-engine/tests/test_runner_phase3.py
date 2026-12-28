"""Tests for Dockerfile-less KinD Phase 3 (Paketo, KinD, OTel, pod_restarts, auth, correlation, batch)."""
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from fastapi.testclient import TestClient
import pytest

RUNNER_DIR = Path(__file__).resolve().parent.parent / "phase3_sandbox"
if str(RUNNER_DIR) not in sys.path:
    sys.path.insert(0, str(RUNNER_DIR))

import runner_phase3 as rp3  # noqa: E402
from app.api import telemetry as telemetry_api  # noqa: E402
from app.core import db  # noqa: E402
from app.main import app  # noqa: E402
from app.phases import runner_phase3 as backend_rp3  # noqa: E402
from app.services import pipeline  # noqa: E402


def _make_sample_evidence(job_id="p3-1-10-abcd1234", **overrides):
    ev = {
        "schema_version": "1.0",
        "job_id": job_id,
        "external_repo": "owner/client-repo",
        "pr_number": 10,
        "expected_sha": "a" * 40,
        "actual_sha": "a" * 40,
        "sha_verified": True,
        "workflow_run_id": 987654,
        "service_name": "orders-service",
        "technology": "python-pip",
        "adapter_version": "2.0.0",
        "build_strategy": "paketo_buildpacks",
        "execution_environment": "ephemeral_kind_kubernetes",
        "build_status": "succeeded",
        "runtime_status": "running",
        "telemetry": {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders-service"}}]},
                "scopeSpans": [{"spans": [{
                    "traceId": "t1", "spanId": "s1", "parentSpanId": "",
                    "name": "GET /health", "kind": "SPAN_KIND_SERVER",
                    "startTimeUnixNano": 1_000_000, "endTimeUnixNano": 5_000_000,
                    "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
                }]}],
            }],
            "spans": [],
            "http_probes": {"tested": 2, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": 0.0, "scope": "probe_derived"},
            "cpu_spike_pct": 12.5,
            "mem_spike_pct": 28.0,
            "sampling_method": "k8s_top_time_series_max",
        },
        "kubernetes_available": False,
        "pod_restarts": None,
        "pod_restarts_source": "unavailable_non_kubernetes_runner",
        "pod_restarts_collected_at": None,
        "field_completeness": {"otel_spans": True, "cpu_spike_pct": True, "mem_spike_pct": True, "error_rate_pct": True, "pod_restarts": False},
        "missing_evidence_reasons": ["pod_restarts"],
        "timestamps": {"started_at": "2026-12-26T00:00:00+00:00", "completed_at": "2026-12-26T00:01:00+00:00"},
    }
    ev.update(overrides)
    return ev


def test_technology_detection_port_discovery_and_go_otel_limitation(tmp_path):
    mvn_root = tmp_path / "mvn_repo"
    (mvn_root / "svc" / "src" / "main" / "resources").mkdir(parents=True)
    (mvn_root / "pom.xml").write_text("<project/>", encoding="utf-8")
    (mvn_root / "svc" / "pom.xml").write_text("<project/>", encoding="utf-8")
    (mvn_root / "svc" / "src" / "main" / "resources" / "application.properties").write_text("server.port=9091\n", encoding="utf-8")
    a_mvn = rp3.detect_technology(mvn_root / "svc", "svc", mvn_root)
    assert a_mvn.name == "java-maven" and a_mvn.port == 9091 and a_mvn.buildpack_env["BP_MAVEN_BUILT_MODULE"] == "svc"

    grd = tmp_path / "grd"
    grd.mkdir()
    (grd / "build.gradle.kts").write_text("", encoding="utf-8")
    assert rp3.detect_technology(grd).name == "java-gradle"

    npm_d = tmp_path / "npm_d"
    npm_d.mkdir()
    (npm_d / "package.json").write_text('{"scripts":{"start":"node index.js"}}', encoding="utf-8")
    assert rp3.detect_technology(npm_d).name == "node-npm"

    pnpm_d = tmp_path / "pnpm_d"
    pnpm_d.mkdir()
    (pnpm_d / "package.json").write_text('{"scripts":{"start":"node dist/index.js"}}', encoding="utf-8")
    (pnpm_d / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    assert rp3.detect_technology(pnpm_d).name == "node-pnpm"

    # Ambiguous Node (no start/index.js/server.js) -> None
    amb_node = tmp_path / "amb_node"
    amb_node.mkdir()
    (amb_node / "package.json").write_text('{"name":"lib"}', encoding="utf-8")
    assert rp3.detect_technology(amb_node) is None

    py_pip = tmp_path / "py_pip"
    py_pip.mkdir()
    (py_pip / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    (py_pip / "main.py").write_text("app = None\n", encoding="utf-8")
    assert rp3.detect_technology(py_pip).name == "python-pip"

    py_poetry = tmp_path / "py_poetry"
    py_poetry.mkdir()
    (py_poetry / "pyproject.toml").write_text("[tool.poetry]\nname='x'\n", encoding="utf-8")
    (py_poetry / "app.py").write_text("", encoding="utf-8")
    assert rp3.detect_technology(py_poetry).name == "python-poetry"

    dn = tmp_path / "dn"
    dn.mkdir()
    (dn / "App.csproj").write_text("<Project/>", encoding="utf-8")
    assert rp3.detect_technology(dn).name == "dotnet"

    # Go without OTel SDK -> otel_supported=False
    go_no_otel = tmp_path / "go_no_otel"
    go_no_otel.mkdir()
    (go_no_otel / "go.mod").write_text("module example.com/app\n", encoding="utf-8")
    (go_no_otel / "main.go").write_text("package main\nfunc main(){}\n", encoding="utf-8")
    a_go = rp3.detect_technology(go_no_otel)
    assert a_go.name == "go-modules" and a_go.otel_supported is False
    assert a_go.otel_unsupported_reason == "unsupported_go_runtime_instrumentation"


def test_kind_execution_paketo_build_real_otel_and_cleanup(monkeypatch, tmp_path):
    repo_dir = tmp_path / "repo"
    svc_dir = repo_dir / "orders-service"
    svc_dir.mkdir(parents=True)
    (svc_dir / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    (svc_dir / "main.py").write_text("app = None\n", encoding="utf-8")

    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("pack", "kubectl", "kind") else None)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)

    sample_otlp = json.dumps({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders-service"}}]},
            "scopeSpans": [{"spans": [{
                "traceId": "tr-k8s", "spanId": "sp-1", "parentSpanId": "",
                "name": "GET /health", "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": 1000, "endTimeUnixNano": 5000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            }]}],
        }]
    })
    cmds = []

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        if cmd[0] == "pack":
            return subprocess.CompletedProcess(cmd, 0, "Successfully built image", "")
        if cmd[:3] == ["kubectl", "get", "--raw"]:
            ts_val = next(metrics_ts)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({
                "items": [{
                    "metadata": {"name": "orders-service-xyz"},
                    "timestamp": ts_val,
                    "containers": [{"name": "orders-service", "usage": {"cpu": "125m", "memory": "128Mi"}}],
                }]
            }), "")
        if cmd[:3] == ["kubectl", "get", "pods"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({
                "items": [{
                    "metadata": {"name": "orders-service-xyz", "labels": {"app": "orders-service"}},
                    "status": {"containerStatuses": [{"restartCount": 0}]},
                }]
            }), "")
        if cmd[:2] == ["kubectl", "run"]:
            return subprocess.CompletedProcess(cmd, 0, "200\n200\n200\n", "")
        if cmd[:2] == ["kubectl", "exec"] and "-c" in cmd and "trace-reader" in cmd:
            return subprocess.CompletedProcess(cmd, 0, sample_otlp + "\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(rp3.subprocess, "run", fake_run)
    metrics_ts = iter(["2026-12-26T00:00:15Z", "2026-12-26T00:00:30Z"])
    ev = rp3.run_runner_phase3(
        job_id="j-kind-1", external_repo="owner/repo", pr_number=5, expected_sha="a" * 40,
        workflow_run_id=101, service_name="orders-service", repo_dir=repo_dir, actual_sha="a" * 40,
    )
    assert ev["build_status"] == "succeeded"
    assert ev["runtime_status"] == "running"
    assert ev["kubernetes_available"] is True
    assert ev["pod_restarts"] == 0
    assert ev["pod_restarts_source"] == "kubernetes_api"
    assert ev["telemetry"]["cpu_spike_pct"] == 25.0
    assert ev["telemetry"]["mem_spike_pct"] == 25.0
    assert len(ev["telemetry"]["resourceSpans"]) == 1
    assert any(c[:2] == ["kind", "load"] for c in cmds)
    assert any(c[:3] == ["kubectl", "delete", "namespace"] for c in cmds)


def test_child_process_tree_cpu_mem_sampling(monkeypatch):
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/bin/ps" if cmd == "ps" else None)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)
    ps_outputs = iter([
        "100 1 5.0 1.0\n101 100 10.0 2.0\n999 1 50.0 20.0\n",
        "100 1 6.0 1.5\n101 100 20.0 3.0\n",
    ])
    monkeypatch.setattr(
        rp3.subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, next(ps_outputs), ""),
    )
    cpu, mem, method = rp3.sample_process_tree_cpu_mem(100, samples=2, interval_s=0.1)
    assert cpu == 26.0 and mem == 4.5 and method == "process_tree_time_series_max"


def test_callback_auth_idempotency_and_non_main_base_branch(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "auth_idem.db"))
    db.init_db()
    repo = db.add_repo("owner/client-repo", installation_id=77)
    db.create_runner_job(
        job_id="j-auth-1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=77, pr_number=10, head_sha="a" * 40, base_branch="release/v2",
        service_name="orders-service", check_id=555, central_repo="org/cscore",
        workflow_file="cscore-runner-phase3.yml", status="dispatched",
    )

    client = TestClient(app)

    # 1. Fail closed (503) when neither RUNNER_CALLBACK_SECRET nor repo api_key is configured
    monkeypatch.setattr(telemetry_api, "RUNNER_CALLBACK_SECRET", "")
    r_503 = client.post("/api/phase3/runner/complete", json={"job_id": "j-auth-1", "evidence": _make_sample_evidence("j-auth-1")})
    assert r_503.status_code == 503

    # 2. 401 on wrong secret
    monkeypatch.setattr(telemetry_api, "RUNNER_CALLBACK_SECRET", "super-secret")
    r_401 = client.post(
        "/api/phase3/runner/complete",
        headers={"X-Cscore-Runner-Secret": "wrong"},
        json={"job_id": "j-auth-1", "evidence": _make_sample_evidence("j-auth-1")},
    )
    assert r_401.status_code == 401

    # 3. Valid secret -> preserves base_branch="release/v2" & returns INCOMPLETE without K8s
    seen_branches = []
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: (seen_branches.append(kw.get("base_branch")) or {"commit_freq": 2.0, "co_deploy_rate": 0.1, "coupling_index": 0.09}))
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: (seen_branches.append(a[4]) or {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []}))
    check_calls = []
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: check_calls.append(a))

    r_ok = client.post(
        "/api/phase3/runner/complete",
        headers={"X-Cscore-Runner-Secret": "super-secret"},
        json={"job_id": "j-auth-1", "evidence": _make_sample_evidence("j-auth-1")},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["decision"] == "INCOMPLETE"
    assert seen_branches == ["release/v2", "release/v2"]
    assert len(check_calls) == 1

    # 4. Duplicate callback -> idempotent replay, no duplicate DB rows or check calls
    r_dup = client.post(
        "/api/phase3/runner/complete",
        headers={"X-Cscore-Runner-Secret": "super-secret"},
        json={"job_id": "j-auth-1", "evidence": _make_sample_evidence("j-auth-1")},
    )
    assert r_dup.status_code == 200 and r_dup.json()["idempotent_replay"] is True
    assert len(check_calls) == 1
    assert len(db.get_canary_runs(repo_id=repo["id"])) == 1
    assert len(db.get_runs(repo_id=repo["id"])) == 1


def test_central_workflow_correlation_authorization_and_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "corr.db"))
    db.init_db()
    client_repo = db.add_repo("owner/client-repo", installation_id=111)
    db.add_repo("org/cscore", installation_id=999)

    db.create_runner_job(
        job_id="j-corr-1", repo_id=client_repo["id"], repo_full_name="owner/client-repo",
        installation_id=111, pr_number=10, head_sha="a" * 40, service_name="orders-service",
        check_id=321, central_repo="org/cscore", workflow_file="cscore-runner-phase3.yml", status="dispatched",
    )

    ev_k8s = _make_sample_evidence(
        job_id="j-corr-1", kubernetes_available=True, pod_restarts=1,
        pod_restarts_source="kubernetes_api", pod_restarts_collected_at="2026-12-26T00:00:30+00:00",
    )
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("evidence.json", json.dumps(ev_k8s))

    tokens_used = []
    monkeypatch.delenv("CSCORE_CENTRAL_WORKFLOW_TOKEN", raising=False)
    monkeypatch.setattr(backend_rp3, "get_installation_token", lambda inst_id: (tokens_used.append(inst_id) or f"tok-{inst_id}"))

    class FakeResp:
        def __init__(self, json_data=None, content=b""):
            self._j = json_data
            self.content = content
        def raise_for_status(self):
            pass
        def json(self):
            return self._j

    def fake_get(url, headers=None, timeout=20):
        if url.endswith("/artifacts"):
            return FakeResp({"artifacts": [{"name": "cscore-phase3-evidence-j-corr-1", "archive_download_url": "https://api.github.com/art/1"}]})
        return FakeResp(content=zbuf.getvalue())

    monkeypatch.setattr(backend_rp3.requests, "get", fake_get)
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 2.0, "co_deploy_rate": 0.1, "coupling_index": 0.09})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []})
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: None)

    res = backend_rp3.correlate_workflow_run_completion("org/cscore", 987654)
    assert res is not None and res["status"] == "completed"
    assert tokens_used == [999]  # Central repo installation token, NOT external client 111!

    # Timeout / stale job expiration -> fail-closed INCOMPLETE
    db.create_runner_job(
        job_id="j-stale-1", repo_id=client_repo["id"], repo_full_name="owner/client-repo",
        installation_id=111, pr_number=12, head_sha="b" * 40, service_name="orders-service",
        check_id=322, central_repo="org/cscore", status="dispatched",
    )
    with db._db_session(commit=True) as conn:
        conn.execute("UPDATE phase3_runner_jobs SET created_at=datetime('now', '-2000 seconds') WHERE job_id='j-stale-1'")
    expired = backend_rp3.expire_stale_runner_jobs(max_age_seconds=900)
    assert expired == ["j-stale-1"]
    assert db.get_runner_job("j-stale-1")["status"] == "failed"


def test_multiservice_pr_batch_and_dispatch_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "batch.db"))
    db.init_db()
    repo = db.add_repo("owner/multi-svc", installation_id=88)

    monkeypatch.setattr(pipeline, "RUNNER_PHASE3_ENABLED", True)
    monkeypatch.setattr(pipeline, "_safe_create_check", lambda *a, **kw: (777, None))
    completed_checks = []
    monkeypatch.setattr(pipeline, "_safe_complete_check", lambda *a, **kw: (completed_checks.append(a) or (True, None)))
    monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {"confirmed_services": ["svc-a", "svc-b"], "discovery_status": "complete", "limitations": []})
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["svc-a", "svc-b"])
    monkeypatch.setattr(pipeline, "collect_repo_history", lambda *a, **kw: {})
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02, "evidence": {}})
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": [], "spec_status": "none"})
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "static_estimation",
        "evidence_complete": False, "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {},
    })

    dispatched = []
    monkeypatch.setattr(backend_rp3, "dispatch_central_runner_workflow", lambda **kw: (dispatched.append(kw) or (True, None)))

    pipeline.run_pipeline(repo, 42, "c" * 40, "develop")
    assert len(dispatched) == 2
    assert completed_checks == []
    j1 = db.get_runner_job(dispatched[0]["job_id"])
    j2 = db.get_runner_job(dispatched[1]["job_id"])
    assert j1["check_id"] == 777 and j2["check_id"] == 777
    assert j1["batch_id"] == j2["batch_id"] and j1["base_branch"] == "develop"

    # Completing j1 alone must NOT complete check; completing j2 completes check!
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []})
    batch_checks = []
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: batch_checks.append(a))

    ev1 = _make_sample_evidence(job_id=j1["job_id"], external_repo="owner/multi-svc", pr_number=42, expected_sha="c" * 40, actual_sha="c" * 40, service_name="svc-a")
    backend_rp3.complete_runner_phase3_job(j1["job_id"], ev1)
    assert len(batch_checks) == 0

    ev2 = _make_sample_evidence(job_id=j2["job_id"], external_repo="owner/multi-svc", pr_number=42, expected_sha="c" * 40, actual_sha="c" * 40, service_name="svc-b")
    backend_rp3.complete_runner_phase3_job(j2["job_id"], ev2)
    assert len(batch_checks) == 1 and batch_checks[0][3] == "neutral"

    # Dispatch failure -> fail-closed INCOMPLETE immediately
    monkeypatch.setattr(backend_rp3, "dispatch_central_runner_workflow", lambda **kw: (False, "502 Bad Gateway"))
    pipeline.run_pipeline(repo, 43, "d" * 40, "main")
    assert len(completed_checks) == 1 and completed_checks[0][3] == "failure"


def test_otel_language_honesty_and_javaagent_manifest(tmp_path):
    # Java Maven gets BP_OPENTELEMETRY_ENABLED=true and OTEL_JAVAAGENT_ENABLED=true in manifest
    mvn_d = tmp_path / "mvn_svc"
    mvn_d.mkdir()
    (mvn_d / "pom.xml").write_text("<project/>", encoding="utf-8")
    a_mvn = rp3.detect_technology(mvn_d, "mvn_svc")
    assert a_mvn.otel_supported is True
    assert a_mvn.buildpack_env["BP_OPENTELEMETRY_ENABLED"] == "true"
    manifest = rp3._build_controlled_k8s_manifests("ns1", "mvn-svc", "img:1", 8080)
    assert "OTEL_JAVAAGENT_ENABLED" in manifest and '"true"' in manifest
    assert "http/protobuf" in manifest

    # Python dependency present WITHOUT initialization -> otel_supported=False
    py_uninit = tmp_path / "py_uninit"
    py_uninit.mkdir()
    (py_uninit / "requirements.txt").write_text("fastapi\nopentelemetry-distro\n", encoding="utf-8")
    (py_uninit / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    a_py_u = rp3.detect_technology(py_uninit)
    assert a_py_u.otel_supported is False and a_py_u.otel_unsupported_reason == "python_otel_dependency_not_initialized"

    # Python WITH initialization -> otel_supported=True
    py_init = tmp_path / "py_init"
    py_init.mkdir()
    (py_init / "requirements.txt").write_text("fastapi\nopentelemetry-instrumentation-fastapi\n", encoding="utf-8")
    (py_init / "main.py").write_text("from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor\n", encoding="utf-8")
    assert rp3.detect_technology(py_init).otel_supported is True

    # Node SDK present WITHOUT initialization -> otel_supported=False
    node_uninit = tmp_path / "node_uninit"
    node_uninit.mkdir()
    (node_uninit / "package.json").write_text('{"scripts":{"start":"node index.js"},"dependencies":{"@opentelemetry/sdk-node":"^0.50.0"}}', encoding="utf-8")
    a_node_u = rp3.detect_technology(node_uninit)
    assert a_node_u.otel_supported is False and a_node_u.otel_unsupported_reason == "node_otel_sdk_not_initialized"

    # .NET package present WITHOUT initialization -> otel_supported=False
    dn_uninit = tmp_path / "dn_uninit"
    dn_uninit.mkdir()
    (dn_uninit / "App.csproj").write_text("<Project><ItemGroup><PackageReference Include=\"OpenTelemetry\" /></ItemGroup></Project>", encoding="utf-8")
    (dn_uninit / "Program.cs").write_text("var builder = WebApplication.CreateBuilder(args);", encoding="utf-8")
    a_dn_u = rp3.detect_technology(dn_uninit)
    assert a_dn_u.otel_supported is False and a_dn_u.otel_unsupported_reason == "dotnet_otel_package_not_initialized"

    # Go SDK dependency present WITHOUT tracer provider -> otel_supported=False
    go_uninit = tmp_path / "go_uninit"
    go_uninit.mkdir()
    (go_uninit / "go.mod").write_text("module x\nrequire go.opentelemetry.io/otel v1.24.0\n", encoding="utf-8")
    (go_uninit / "main.go").write_text("package main\nfunc main(){}\n", encoding="utf-8")
    a_go_u = rp3.detect_technology(go_uninit)
    assert a_go_u.otel_supported is False and a_go_u.otel_unsupported_reason == "go_otel_dependency_without_tracer_provider"


def test_metrics_server_timestamps_cached_vs_fresh_and_otel_span_mapping(monkeypatch, tmp_path):
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/kubectl" if cmd == "kubectl" else None)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)

    # 1. Repeated cached timestamp -> rejected as insufficient_fresh_metrics_timestamps
    cached_json = json.dumps({
        "items": [{"metadata": {"name": "svc-pod"}, "timestamp": "2026-12-26T00:00:15Z", "containers": [{"usage": {"cpu": "250m", "memory": "256Mi"}}]}]
    })
    clock = iter([0.0, 5.0, 10.0, 45.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(clock, 50.0))
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, cached_json, ""))
    c_cached, m_cached, meth_cached = rp3.sample_k8s_pod_metrics("ns", "svc", observation_timeout_s=40.0, poll_interval_s=5.0)
    assert c_cached is None and m_cached is None and meth_cached == "insufficient_fresh_metrics_timestamps"

    # 2. Distinct timestamps -> picks max CPU% and Mem%
    fresh_iter = iter([
        json.dumps({"items": [{"metadata": {"name": "svc-pod"}, "timestamp": "2026-12-26T00:00:15Z", "containers": [{"usage": {"cpu": "100m", "memory": "128Mi"}}]}]}),
        json.dumps({"items": [{"metadata": {"name": "svc-pod"}, "timestamp": "2026-12-26T00:00:30Z", "containers": [{"usage": {"cpu": "250m", "memory": "256Mi"}}]}]}),
    ])
    clock2 = iter([0.0, 5.0, 10.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(clock2, 5.0))
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, next(fresh_iter), ""))
    c_ok, m_ok, meth_ok = rp3.sample_k8s_pod_metrics("ns", "svc", observation_timeout_s=40.0, poll_interval_s=5.0)
    assert c_ok == 50.0 and m_ok == 50.0 and meth_ok == "k8s_metrics_api_time_series_max"

    # 3. Empty OTLP spans -> evidence_complete=False (INCOMPLETE)
    ev_empty = _make_sample_evidence(
        kubernetes_available=True, pod_restarts=0,
        telemetry={"resourceSpans": [], "spans": [], "http_probes": {"tested": 1, "http_5xx_count": 0}, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0},
        field_completeness={"otel_spans": False, "cpu_spike_pct": True, "mem_spike_pct": True, "error_rate_pct": True, "pod_restarts": True},
    )
    mapped_empty = backend_rp3.map_runner_evidence_to_phase3(ev_empty)
    assert mapped_empty["evidence_complete"] is False
    assert "max_call_depth" in mapped_empty["missing_features"]

    # 4. Valid parent-child SERVER -> CLIENT spans -> max_call_depth=2, sync_call_count=1
    ev_parent_child = _make_sample_evidence(
        kubernetes_available=True, pod_restarts=0,
        telemetry={
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders-service"}}]},
                "scopeSpans": [{"spans": [
                    {"traceId": "t1", "spanId": "sp-root", "parentSpanId": "", "name": "GET /orders", "kind": "SPAN_KIND_SERVER", "startTimeUnixNano": 1000, "endTimeUnixNano": 5000, "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}]},
                    {"traceId": "t1", "spanId": "sp-child", "parentSpanId": "sp-root", "name": "GET /payments", "kind": "SPAN_KIND_CLIENT", "startTimeUnixNano": 2000, "endTimeUnixNano": 4000, "attributes": [{"key": "http.method", "value": {"stringValue": "GET"}}]},
                ]}],
            }],
            "spans": [],
            "http_probes": {"tested": 1, "http_5xx_count": 0},
            "cpu_spike_pct": 10.0,
            "mem_spike_pct": 20.0,
        },
    )
    mapped_pc = backend_rp3.map_runner_evidence_to_phase3(ev_parent_child)
    assert mapped_pc["evidence_complete"] is True
    assert mapped_pc["features"]["max_call_depth"] == 2
    assert mapped_pc["features"]["sync_call_count"] == 1


def test_controlled_pod_restart_count_progression_and_missing_metrics(monkeypatch):
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/kubectl" if cmd == "kubectl" else None)

    pod_states = iter([
        json.dumps({"items": [{"metadata": {"name": "svc-pod-1", "labels": {"app": "svc"}}, "status": {"containerStatuses": [{"restartCount": 0}]}}]}),
        json.dumps({"items": [{"metadata": {"name": "svc-pod-1", "labels": {"app": "svc"}}, "status": {"containerStatuses": [{"restartCount": 1}]}}]}),
        json.dumps({"items": []}),
    ])
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, next(pod_states), ""))

    r0, src0, _ = rp3.collect_kubernetes_pod_restarts("svc", namespace="ns")
    assert r0 == 0 and src0 == "kubernetes_api"

    r1, src1, _ = rp3.collect_kubernetes_pod_restarts("svc", namespace="ns")
    assert r1 == 1 and src1 == "kubernetes_api"

    r_miss, src_miss, _ = rp3.collect_kubernetes_pod_restarts("svc", namespace="ns")
    assert r_miss is None and src_miss == "kubernetes_pod_not_found"

    # Metrics Server unavailable -> cpu/mem remain None (never silently 0)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)
    clock = iter([0.0, 5.0, 45.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(clock, 50.0))
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "error: Metrics API not available"))
    cpu, mem, method = rp3.sample_k8s_pod_metrics("ns", "svc", observation_timeout_s=40.0, poll_interval_s=5.0)
    assert cpu is None and mem is None and method == "insufficient_fresh_metrics_timestamps"


def test_java_readiness_probe_spring_env_and_bounded_memory(tmp_path):
    # 1. With spring-boot-starter-actuator -> /actuator/health readinessProbe
    act_dir = tmp_path / "svc_act"
    act_dir.mkdir()
    (act_dir / "pom.xml").write_text("<project><dependency><artifactId>spring-boot-starter-actuator</artifactId></dependency></project>", encoding="utf-8")
    a_act = rp3.detect_technology(act_dir, "svc_act")
    assert a_act.health_paths[0] == "/actuator/health"

    # 2. Without actuator -> '/' readinessProbe (never assumes Actuator)
    no_act_dir = tmp_path / "svc_no_act"
    no_act_dir.mkdir()
    (no_act_dir / "pom.xml").write_text("<project/>", encoding="utf-8")
    a_no = rp3.detect_technology(no_act_dir, "svc_no_act")
    assert a_no.health_paths[0] == "/"

    manifest = rp3._build_controlled_k8s_manifests("ns1", "visits-service", "img:1", 8080, readiness_path="/actuator/health", is_java=True)
    assert "readinessProbe:" in manifest
    assert "path: /actuator/health" in manifest
    assert 'memory: "1024Mi"' in manifest and 'cpu: "1000m"' in manifest
    assert "SPRING_CLOUD_CONFIG_ENABLED" in manifest
    assert "SPRING_CLOUD_CONFIG_IMPORT_CHECK_ENABLED" in manifest
    assert "EUREKA_CLIENT_ENABLED" in manifest
    assert "SPRING_BOOT_ADMIN_CLIENT_ENABLED" in manifest


def test_restart_diagnostics_redaction_and_probe_connection_failure_counting(monkeypatch, tmp_path):
    # 1. Diagnostics collect terminated reason/exit code and redact tokens
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/kubectl" if cmd == "kubectl" else None)

    def fake_diag_run(cmd, **kw):
        if cmd[:3] == ["kubectl", "get", "pods"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({
                "items": [{
                    "status": {
                        "conditions": [{"type": "Ready", "status": "False", "reason": "ContainersNotReady"}],
                        "containerStatuses": [{"lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}],
                    }
                }]
            }), "")
        if cmd[:3] == ["kubectl", "get", "events"]:
            return subprocess.CompletedProcess(cmd, 0, "BackOff Back-off restarting failed container", "")
        if cmd[:2] == ["kubectl", "logs"] and "--previous" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "Authorization: Bearer supersecrettoken12345\nghp_abcdefghij123456\nOutOfMemoryError", "")
        return subprocess.CompletedProcess(cmd, 0, "Starting JVM...", "")

    monkeypatch.setattr(rp3.subprocess, "run", fake_diag_run)
    diag = rp3.collect_k8s_runtime_diagnostics("ns1", "visits-service")
    assert diag["last_terminated_reason"] == "OOMKilled"
    assert diag["last_exit_code"] == 137
    assert "supersecrettoken12345" not in diag["previous_logs"]
    assert "ghp_abcdefghij123456" not in diag["previous_logs"]
    assert "[REDACTED]" in diag["previous_logs"] and "[REDACTED_TOKEN]" in diag["previous_logs"]

    # 2. Connection-refused probe (000 once per URL) -> tested=0, http_5xx_count=0, connection_failures=2
    repo_dir = tmp_path / "repo"
    svc_dir = repo_dir / "svc"
    svc_dir.mkdir(parents=True)
    (svc_dir / "pom.xml").write_text("<project/>", encoding="utf-8")
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("pack", "kubectl", "kind") else None)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)

    def fake_conn_refused_run(cmd, **kw):
        if cmd[0] == "pack":
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        if cmd[:2] == ["kubectl", "run"]:
            # Each attempted request produces ONE 000 line (not two)
            return subprocess.CompletedProcess(cmd, 0, "000\n000\n", "")
        if cmd[:3] == ["kubectl", "get", "pods"] and "-l" not in cmd:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"items": [{"metadata": {"name": "svc-1", "labels": {"app": "svc"}}, "status": {"containerStatuses": [{"restartCount": 0}]}}]}), "")
        if cmd[:3] == ["kubectl", "get", "--raw"]:
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    clock = iter([0.0, 5.0, 45.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(clock, 50.0))
    monkeypatch.setattr(rp3.subprocess, "run", fake_conn_refused_run)
    ev = rp3.run_runner_phase3(
        job_id="j-conn-0", external_repo="o/r", pr_number=1, expected_sha="a" * 40,
        workflow_run_id=10, service_name="svc", repo_dir=repo_dir, actual_sha="a" * 40,
    )
    probes = ev["telemetry"]["http_probes"]
    assert probes["tested"] == 0
    assert probes["http_5xx_count"] == 0
    assert probes["connection_failures"] == 2
    assert probes["probe_error_rate_pct"] is None


def test_complete_runner_job_persists_real_evidence_source_in_check_report(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ev_src.db"))
    db.init_db()
    repo = db.add_repo("owner/client-repo", installation_id=77)
    db.create_runner_job(
        job_id="j-src-1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=77, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="orders-service", check_id=901, central_repo="org/cscore",
        workflow_file="cscore-runner-phase3.yml", status="dispatched",
    )
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 2.0, "co_deploy_rate": 0.1, "coupling_index": 0.09})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [], "downstream_services": []})

    check_reports = []
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: check_reports.append(a))

    res = backend_rp3.complete_runner_phase3_job("j-src-1", _make_sample_evidence("j-src-1"))
    assert res["phase3_evidence_source"] == "instrumented_runtime"
    assert res["phase3_status"] == "running"
    assert "| Phase 3 Evidence Source | `instrumented_runtime` (running) |" in check_reports[0][5]
    assert "Phase 3 Evidence Source | `unknown`" not in check_reports[0][5]


def test_otel_sidecar_volume_trace_retrieval_and_java_buildpack_fallback(monkeypatch, tmp_path):
    # 1. Manifest uses shared emptyDir /otel-out and busybox trace-reader sidecar (not scratch cat)
    manifest = rp3._build_controlled_k8s_manifests("ns-otel", "visits-service", "img:1", 8080, "/actuator/health", is_java=True)
    assert "mountPath: /otel-out" in manifest
    assert "path: /otel-out/traces.json" in manifest
    assert "name: trace-reader" in manifest
    assert "image: busybox:1.36" in manifest
    assert "fsGroup: 10001" in manifest

    # 2. If default pack build omits opentelemetry layer for Java, retries with explicit buildpacks
    svc_dir = tmp_path / "svc_java"
    svc_dir.mkdir()
    (svc_dir / "pom.xml").write_text("<project/>", encoding="utf-8")
    adapter = rp3.detect_technology(svc_dir, "svc_java")
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/pack" if cmd == "pack" else None)

    pack_cmds = []
    def fake_pack(cmd, **kw):
        pack_cmds.append(cmd)
        if len(pack_cmds) == 1:
            return subprocess.CompletedProcess(cmd, 0, "Successfully built without otel", "")
        return subprocess.CompletedProcess(cmd, 0, "paketo-buildpacks/opentelemetry contributed", "")

    monkeypatch.setattr(rp3.subprocess, "run", fake_pack)
    ok, err = rp3.build_paketo_image(svc_dir, "img:1", adapter)
    assert ok and err is None
    assert len(pack_cmds) == 2
    assert "paketo-buildpacks/opentelemetry" in pack_cmds[1]

    # 3. Empty or failing trace-reader exec records diagnostics and keeps resourceSpans=[]
    spans_bad, errs = rp3._parse_otel_file_export("{bad-json\n")
    assert spans_bad == [] and errs == 1


def test_resource_usage_unit_conversion_stats_and_partial_unavailable(monkeypatch):
    # 3. CPU and Memory unit conversion
    assert rp3._parse_k8s_cpu_millicores("250000000n") == 250.0
    assert rp3._parse_k8s_cpu_millicores("50000u") == 50.0
    assert rp3._parse_k8s_cpu_millicores("450m") == 450.0
    assert rp3._parse_k8s_cpu_millicores("1.5") == 1500.0
    assert rp3._parse_k8s_mem_mi("1024Ki") == 1.0
    assert rp3._parse_k8s_mem_mi("310Mi") == 310.0
    assert rp3._parse_k8s_mem_mi("1Gi") == 1024.0

    # 1 & 2. Collect timestamped samples and compute avg/peak/min
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/kubectl" if cmd == "kubectl" else None)
    monkeypatch.setattr(rp3.time, "sleep", lambda _: None)
    clock = iter([0.0, 1.0, 6.0, 12.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(clock, 12.0))
    responses = iter([
        json.dumps({"items": [{"metadata": {"name": "svc-1"}, "timestamp": "2026-12-26T18:00:00Z", "containers": [{"usage": {"cpu": "200m", "memory": "256Mi"}}]}]}),
        json.dumps({"items": [{"metadata": {"name": "svc-1"}, "timestamp": "2026-12-26T18:00:15Z", "containers": [{"usage": {"cpu": "800m", "memory": "512Mi"}}]}]}),
    ])
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, next(responses), ""))

    cpu_peak, mem_peak, method, ru = rp3.collect_k8s_resource_usage(
        "ns", "svc", cpu_limit_m=1000.0, mem_limit_mi=1024.0, cpu_request_m=200.0, mem_request_mi=384.0
    )
    assert cpu_peak == 80.0 and mem_peak == 50.0 and method == "k8s_metrics_api_time_series_max"
    assert ru["collection_status"] == "complete"
    assert ru["sample_count"] == 2
    assert ru["cpu"]["average_usage_millicores"] == 500.0
    assert ru["cpu"]["peak_usage_millicores"] == 800.0
    assert ru["cpu"]["average_utilization_pct"] == 50.0
    assert ru["cpu"]["peak_utilization_pct"] == 80.0
    assert ru["cpu"]["minimum_utilization_pct"] == 20.0
    assert ru["cpu"]["request_millicores"] == 200.0 and ru["cpu"]["limit_millicores"] == 1000.0
    assert ru["memory"]["average_usage_mib"] == 384.0
    assert ru["memory"]["peak_usage_mib"] == 512.0
    assert ru["memory"]["minimum_utilization_pct"] == 25.0
    assert len(ru["cpu"]["samples"]) == 2 and len(ru["memory"]["samples"]) == 2

    # 4. Missing Metrics Server -> unavailable, never fabricated zeros
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: None)
    c_u, m_u, meth_u, ru_u = rp3.collect_k8s_resource_usage("ns", "svc")
    assert c_u is None and m_u is None and meth_u == "kubectl_unavailable"
    assert ru_u["collection_status"] == "unavailable"
    assert ru_u["cpu"]["average_utilization_pct"] is None
    assert ru_u["memory"]["average_usage_mib"] is None

    # 5. Partial samples (1 sample before timeout) preserved and marked partial
    monkeypatch.setattr(rp3.shutil, "which", lambda cmd: "/usr/bin/kubectl" if cmd == "kubectl" else None)
    p_clock = iter([0.0, 1.0, 50.0])
    monkeypatch.setattr(rp3.time, "monotonic", lambda: next(p_clock, 50.0))
    p_resp = json.dumps({"items": [{"metadata": {"name": "svc-1"}, "timestamp": "2026-12-26T18:01:00Z", "containers": [{"usage": {"cpu": "450m", "memory": "300Mi"}}]}]})
    monkeypatch.setattr(rp3.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, p_resp, ""))
    c_p, m_p, meth_p, ru_p = rp3.collect_k8s_resource_usage("ns", "svc", cpu_limit_m=1000.0, mem_limit_mi=1024.0, min_distinct_timestamps=2, observation_timeout_s=40.0)
    assert c_p is None and m_p is None and meth_p == "insufficient_fresh_metrics_timestamps"
    assert ru_p["collection_status"] == "partial"
    assert ru_p["sample_count"] == 1
    assert ru_p["cpu"]["peak_usage_millicores"] == 450.0
    assert ru_p["memory"]["peak_usage_mib"] == 300.0


def test_resource_usage_validation_github_report_and_risk_isolation(monkeypatch, tmp_path):
    from app.github.checks import build_report

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test_ru.db"))
    db.init_db()
    repo = db.add_repo("org/ru-svc", installation_id=1)

    # 6. Old evidence artifact without resource_usage remains valid
    old_ev = _make_sample_evidence("j-old-ru")
    pending_old = {
        "job_id": "j-old-ru",
        "repo_full_name": "owner/client-repo",
        "pr_number": 10,
        "head_sha": "a" * 40,
        "service_name": "orders-service",
        "workflow_run_id": 987654,
    }
    ok_old, errs_old = backend_rp3.validate_runner_evidence(old_ev, pending_old)
    assert ok_old is True and errs_old == []

    # Malformed optional resource_usage is non-blocking (does not fail required runtime validation)
    bad_ev = _make_sample_evidence("j-old-ru", resource_usage={"schema_version": "1.0", "collection_status": "bogus", "sample_count": -1})
    ok_bad, errs_bad = backend_rp3.validate_runner_evidence(bad_ev, pending_old)
    assert ok_bad is True and errs_bad == []

    # Workflow Metrics Server step must be best-effort (never hard-exit 1 on Metrics Server unavailability)
    wf_path = tmp_path.parent
    from pathlib import Path
    wf_text = (Path(__file__).resolve().parents[3] / ".github" / "workflows" / "cscore-runner-phase3.yml").read_text(encoding="utf-8")
    assert "exit 1" not in wf_text.split("Install & Verify Kubernetes Metrics Server")[1].split("Fetch External PR Commit Snapshot")[0]

    # 7, 8, 9. New artifact preserves timestamped samples, renders GitHub Check section, and missing resource_usage does not cause INCOMPLETE
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []})

    captured_reports = []
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: captured_reports.append(a[5]))

    ru_payload = {
        "schema_version": "1.0",
        "collection_status": "complete",
        "source": "Kubernetes Metrics API",
        "observation_duration_seconds": 15.2,
        "sample_count": 2,
        "first_sample_timestamp": "2026-12-26T18:00:00+00:00",
        "last_sample_timestamp": "2026-12-26T18:00:15+00:00",
        "cpu": {
            "average_usage_millicores": 450.0,
            "peak_usage_millicores": 820.0,
            "average_utilization_pct": 45.0,
            "peak_utilization_pct": 82.0,
            "minimum_utilization_pct": 20.0,
            "limit_millicores": 1000.0,
            "request_millicores": 200.0,
            "sample_count": 2,
            "samples": [
                {"timestamp": "2026-12-26T18:00:00+00:00", "usage_millicores": 200.0, "utilization_pct": 20.0},
                {"timestamp": "2026-12-26T18:00:15+00:00", "usage_millicores": 820.0, "utilization_pct": 82.0},
            ],
        },
        "memory": {
            "average_usage_mib": 310.0,
            "peak_usage_mib": 420.0,
            "average_utilization_pct": 31.0,
            "peak_utilization_pct": 42.0,
            "minimum_utilization_pct": 25.0,
            "limit_mib": 1024.0,
            "request_mib": 384.0,
            "sample_count": 2,
            "samples": [
                {"timestamp": "2026-12-26T18:00:00+00:00", "usage_mib": 256.0, "utilization_pct": 25.0},
                {"timestamp": "2026-12-26T18:00:15+00:00", "usage_mib": 420.0, "utilization_pct": 42.0},
            ],
        },
    }
    db.create_runner_job(
        job_id="j-ru-1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="orders-service", check_id=55, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-ru-1",
    )
    ev_with_ru = _make_sample_evidence("j-ru-1", kubernetes_available=True, pod_restarts=0, resource_usage=ru_payload)
    res_with_ru = backend_rp3.complete_runner_phase3_job("j-ru-1", ev_with_ru)
    assert res_with_ru["decision"] == "LOW_RISK"
    assert res_with_ru["resource_usage"]["cpu"]["samples"][1]["usage_millicores"] == 820.0
    assert "### Runtime Resource Analysis (Informational Only)" in captured_reports[0]
    assert "- Peak: 82.0%" in captured_reports[0]
    assert "- Peak Consumption: 820.0m" in captured_reports[0]
    assert "**Usage Timeline:**" in captured_reports[0]

    # 9 & 10. Missing CPU/memory (null) does not make Phase 3 INCOMPLETE and does not change cscore/decision
    db.create_runner_job(
        job_id="j-ru-none", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="orders-service", check_id=56, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-ru-none",
    )
    ev_no_ru = _make_sample_evidence("j-ru-none", kubernetes_available=True, pod_restarts=0)
    ev_no_ru["telemetry"]["cpu_spike_pct"] = None
    ev_no_ru["telemetry"]["mem_spike_pct"] = None
    ev_no_ru["field_completeness"]["cpu_spike_pct"] = False
    ev_no_ru["field_completeness"]["mem_spike_pct"] = False
    res_no_ru = backend_rp3.complete_runner_phase3_job("j-ru-none", ev_no_ru)
    assert res_no_ru["decision"] == res_with_ru["decision"] == "LOW_RISK"
    assert res_no_ru["cscore"] == res_with_ru["cscore"]
    assert res_no_ru["evidence_complete"] is True
    assert "- **Status:** Unavailable" in captured_reports[1]

    # Direct build_report check for unavailable without fabricating zeros
    empty_report = build_report("svc", {"decision": "INCOMPLETE", "threshold": 40.5, "features": {"commit_freq": 0, "co_deploy_rate": 0}}, {"coupling_index": 0.0}, {"blast_radius": 0, "api_changes": 0, "downstream_count": 0, "downstream_services": [], "breaking_messages": []})
    assert "### Runtime Resource Analysis (Informational Only)" in empty_report
    assert "- **CPU:** Unavailable" in empty_report


def test_waiting_notice_progress_callbacks_and_failure_messages(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app.api import telemetry as telemetry_api
    from app.github import checks
    from app.main import app

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test_prog.db"))
    db.init_db()
    repo = db.add_repo("owner/client-repo", installation_id=1)

    # 1. create_check includes initial waiting notice & in_progress status
    posted = []
    patched = []

    class FakeResp:
        def __init__(self, cid=777):
            self._cid = cid
        def raise_for_status(self):
            pass
        def json(self):
            return {"id": self._cid}

    monkeypatch.setattr(checks, "_headers", lambda inst: {"Authorization": "token t"})
    monkeypatch.setattr(checks.requests, "post", lambda url, headers=None, json=None, timeout=30: (posted.append(json), FakeResp(777))[1])
    monkeypatch.setattr(checks.requests, "patch", lambda url, headers=None, json=None, timeout=20: (patched.append(json), FakeResp(777))[1])

    cid = checks.create_check(1, "owner/client-repo", "a" * 40)
    assert cid == 777
    assert posted[0]["status"] == "in_progress"
    assert posted[0]["output"]["title"] == "C-Score Runtime Analysis in Progress"
    assert "No client-side Dockerfile is required" in posted[0]["output"]["summary"]

    # 2. update_check_progress deduplicates identical stage updates and keeps status=in_progress
    assert checks.update_check_progress(1, "owner/client-repo", cid, "Building Microservices", dockerfile_less=True) is True
    assert checks.update_check_progress(1, "owner/client-repo", cid, "Building Microservices", dockerfile_less=True) is False
    assert len(patched) == 1
    assert patched[0]["status"] == "in_progress"
    assert "conclusion" not in patched[0]
    assert "does not need a Dockerfile" in patched[0]["output"]["summary"]

    # 3. Authenticated /api/phase3/runner/progress validates job, secret, SHA, repo, PR, and stage
    db.create_runner_job(
        job_id="j-prog-1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="orders-service", check_id=cid, central_repo="org/c",
        workflow_file="w.yml", batch_id="b-prog-1", status="dispatched",
    )
    monkeypatch.setattr(telemetry_api, "RUNNER_CALLBACK_SECRET", "top-secret-prog")
    client = TestClient(app)

    bad_auth = client.post(
        "/api/phase3/runner/progress",
        json={"job_id": "j-prog-1", "external_repo": "owner/client-repo", "pr_number": 10, "expected_sha": "a" * 40, "stage": "Deploying Microservices"},
        headers={"x-cscore-runner-secret": "wrong"},
    )
    assert bad_auth.status_code == 401

    bad_sha = client.post(
        "/api/phase3/runner/progress",
        json={"job_id": "j-prog-1", "external_repo": "owner/client-repo", "pr_number": 10, "expected_sha": "b" * 40, "stage": "Deploying Microservices"},
        headers={"x-cscore-runner-secret": "top-secret-prog"},
    )
    assert bad_sha.status_code == 400

    ok_prog = client.post(
        "/api/phase3/runner/progress",
        json={"job_id": "j-prog-1", "external_repo": "owner/client-repo", "pr_number": 10, "expected_sha": "a" * 40, "stage": "Deploying Microservices", "workflow_run_id": 555},
        headers={"x-cscore-runner-secret": "top-secret-prog"},
    )
    assert ok_prog.status_code == 200
    assert ok_prog.json()["accepted"] is True
    assert patched[-1]["status"] == "in_progress"
    assert "conclusion" not in patched[-1]

    # 4. Build failure / startup timeout never become HIGH_RISK -> INCOMPLETE with clear notice
    db.create_runner_job(
        job_id="j-build-fail", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="orders-service", check_id=cid, central_repo="org/c",
        workflow_file="w.yml", batch_id="b-bf-1", status="dispatched",
    )
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []})
    bf_ev = _make_sample_evidence("j-build-fail", build_status="build_failed", runtime_status="not_run")
    bf_ev["telemetry"]["resourceSpans"] = []
    bf_ev["field_completeness"]["otel_spans"] = False
    bf_res = backend_rp3.complete_runner_phase3_job("j-build-fail", bf_ev, complete_github_check=False)
    assert bf_res["decision"] == "INCOMPLETE"
    assert "build failed" in bf_res["phase3_error"].lower()

    # Completed job rejects subsequent progress callbacks
    stale_prog = client.post(
        "/api/phase3/runner/progress",
        json={"job_id": "j-build-fail", "external_repo": "owner/client-repo", "pr_number": 10, "expected_sha": "a" * 40, "stage": "Collecting Runtime Telemetry"},
        headers={"x-cscore-runner-secret": "top-secret-prog"},
    )
    assert stale_prog.status_code == 200
    assert stale_prog.json()["accepted"] is False


def test_monotonic_progress_and_multi_service_batch_concurrency(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from app.github import checks

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test_batch_prog.db"))
    db.init_db()
    repo = db.add_repo("owner/client-repo", installation_id=1)

    patched_calls = []
    completed_calls = []

    class FakeResp:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(checks, "_headers", lambda inst: {"Authorization": "token t"})
    monkeypatch.setattr(checks.requests, "patch", lambda url, headers=None, json=None, timeout=20: (patched_calls.append(json), FakeResp())[1])
    monkeypatch.setattr(backend_rp3, "complete_check", lambda *a, **kw: completed_calls.append(a))
    monkeypatch.setattr(backend_rp3, "get_phase1_features", lambda *a, **kw: {"commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.02})
    monkeypatch.setattr(backend_rp3, "get_phase2_features", lambda *a, **kw: {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": []})

    # Two sibling jobs in the same PR batch sharing check_id=888
    db.create_runner_job(
        job_id="j-visits", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="visits-service", check_id=888, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-multi-1", status="dispatched",
    )
    db.create_runner_job(
        job_id="j-vets", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=10, head_sha="a" * 40, base_branch="main",
        service_name="vets-service", check_id=888, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-multi-1", status="dispatched",
    )

    # 1. Forward transitions accepted: Building -> Deploying -> Collecting
    r1 = backend_rp3.record_runner_phase3_progress(
        job_id="j-visits", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Building Microservices"
    )
    r2 = backend_rp3.record_runner_phase3_progress(
        job_id="j-visits", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Deploying Microservices"
    )
    r3 = backend_rp3.record_runner_phase3_progress(
        job_id="j-visits", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Collecting Runtime Telemetry"
    )
    assert r1["accepted"] and r2["accepted"] and r3["accepted"]

    # 2. Delayed Building callback after Deploying/Collecting is rejected
    r_stale = backend_rp3.record_runner_phase3_progress(
        job_id="j-visits", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Building Microservices"
    )
    assert r_stale["accepted"] is False
    assert "out_of_order_regression" in r_stale["reason"]

    # 3. Duplicate stage callback does not trigger GitHub API update
    patch_count_before = len(patched_calls)
    r_dup = backend_rp3.record_runner_phase3_progress(
        job_id="j-visits", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Collecting Runtime Telemetry"
    )
    assert r_dup["accepted"] is True and r_dup["changed"] is False and r_dup["check_updated"] is False
    assert len(patched_calls) == patch_count_before

    # 4, 5, 6, 7. Slower sibling at Building does not overwrite visits-service's Collecting stage;
    # aggregate summary lists both services and overall stage is least advanced active job (Building Microservices).
    r_vets = backend_rp3.record_runner_phase3_progress(
        job_id="j-vets", external_repo="owner/client-repo", pr_number=10, expected_sha="a" * 40, stage="Building Microservices"
    )
    assert r_vets["accepted"] is True
    latest_summary = patched_calls[-1]["output"]["summary"]
    assert "`visits-service` — Collecting Runtime Telemetry" in latest_summary
    assert "`vets-service` — Building Microservices" in latest_summary
    assert "Runtime analysis in progress — 2 services" in latest_summary
    assert "Current stage: Building Microservices" in latest_summary
    assert patched_calls[-1]["output"]["title"].endswith("Building Microservices")

    # 8. Completing visits-service while vets-service is still dispatched does NOT finalize or emit Finalizing Risk Assessment
    ev_visits = _make_sample_evidence("j-visits", service_name="visits-service", kubernetes_available=True, pod_restarts=0)
    backend_rp3.complete_runner_phase3_job("j-visits", ev_visits)
    assert len(completed_calls) == 0
    assert not any("Finalizing Risk Assessment" in p["output"]["title"] for p in patched_calls)

    # 9 & 10. Concurrent completion of remaining sibling + duplicate completion of visits-service finalizes EXACTLY ONCE
    db.create_runner_job(
        job_id="j-c1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=11, head_sha="a" * 40, base_branch="main",
        service_name="svc-1", check_id=889, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-conc-1", status="dispatched",
    )
    db.create_runner_job(
        job_id="j-c2", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=11, head_sha="a" * 40, base_branch="main",
        service_name="svc-2", check_id=889, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-conc-1", status="dispatched",
    )
    completed_calls.clear()
    barrier = threading.Barrier(2)

    def _finish(jid, svc):
        ev = _make_sample_evidence(jid, pr_number=11, service_name=svc, kubernetes_available=True, pod_restarts=0)
        barrier.wait(timeout=5)
        return backend_rp3.complete_runner_phase3_job(jid, ev)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_finish, "j-c1", "svc-1")
        f2 = pool.submit(_finish, "j-c2", "svc-2")
        f1.result()
        f2.result()

    assert len(completed_calls) == 1

    # 11. Failed/incomplete sibling preserves fail-closed INCOMPLETE behavior
    db.create_runner_job(
        job_id="j-f1", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=12, head_sha="a" * 40, base_branch="main",
        service_name="svc-ok", check_id=890, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-fail-1", status="dispatched",
    )
    db.create_runner_job(
        job_id="j-f2", repo_id=repo["id"], repo_full_name="owner/client-repo",
        installation_id=1, pr_number=12, head_sha="a" * 40, base_branch="main",
        service_name="svc-bad", check_id=890, central_repo="org/c",
        workflow_file="w.yml", batch_id="batch-fail-1", status="dispatched",
    )
    completed_calls.clear()
    backend_rp3.complete_runner_phase3_job("j-f1", _make_sample_evidence("j-f1", pr_number=12, service_name="svc-ok", kubernetes_available=True, pod_restarts=0))
    ev_bad = _make_sample_evidence("j-f2", pr_number=12, service_name="svc-bad", build_status="build_failed", runtime_status="not_run")
    ev_bad["telemetry"]["resourceSpans"] = []
    ev_bad["field_completeness"]["otel_spans"] = False
    backend_rp3.complete_runner_phase3_job("j-f2", ev_bad)
    assert len(completed_calls) == 1
    assert completed_calls[0][3] == "failure"
    assert "Technical Execution Failure" in completed_calls[0][4]
