"""Stage 4: Cross-Stack Compatibility & Evidence Integrity Validation Suite.

Exercises the full C-Score Engine pipeline:
Repository Discovery -> Phase 1 -> Phase 2 -> Phase 3 -> Feature Provenance ->
ML Evaluation -> Governance -> GitHub Check
across a 10-project fixture matrix plus semantic-integrity, ML contract,
governance, and RepoScanCache reliability tests.
"""
from datetime import datetime, timezone
import inspect
import os
import sys

import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import MODEL_FEATURES, MODEL_PATH, THRESHOLD
from app.core.provenance import (
    RepoScanCache,
    make_provenance,
    resolve_feature_provenance,
)
from app.github.checks import classify_check_outcome
from app.ml import scorer
from app.phases import discovery, phase1, phase2, phase3
from app.services import pipeline


def _make_github_transport(trees_by_ref: dict[str, list[str]], files_by_ref: dict[str, dict[str, str]], pr_files: list[str], commits_by_service: dict[str, int] | None = None):
    calls = {"tree": 0, "file": 0, "contents": 0}
    now_iso = datetime.now(timezone.utc).isoformat()

    def _gh_get(inst, path, params=None):
        ref = (params or {}).get("ref") or next(iter(trees_by_ref.keys()), "main")
        if "/git/trees/" in path:
            calls["tree"] += 1
            t_ref = path.split("/git/trees/")[-1].split("?")[0]
            return {
                "tree": [{"type": "blob", "path": p} for p in trees_by_ref.get(t_ref, [])],
                "truncated": False,
            }
        if "/contents" in path:
            calls["contents"] += 1
            prefix = path.split("/contents", 1)[-1].lstrip("/")
            if prefix in files_by_ref.get(ref, {}):
                import base64
                raw = files_by_ref[ref][prefix].encode("utf-8")
                return {"type": "file", "name": prefix.split("/")[-1], "content": base64.b64encode(raw).decode("ascii")}
            tree = trees_by_ref.get(ref, [])
            seen: set[str] = set()
            entries = []
            for p in tree:
                if prefix:
                    if not p.startswith(prefix + "/"):
                        continue
                    rest = p[len(prefix) + 1 :]
                else:
                    rest = p
                if not rest:
                    continue
                first = rest.split("/", 1)[0]
                if first in seen:
                    continue
                seen.add(first)
                entries.append({
                    "type": "dir" if "/" in rest else "file",
                    "name": first,
                    "path": f"{prefix}/{first}" if prefix else first,
                })
            return entries
        if path.endswith("/pulls/10/files"):
            return [{"filename": p} for p in pr_files]
        if path.endswith("/commits"):
            # Return synthetic commits for Phase 1 30-day window
            return [{"sha": f"c{i}", "commit": {"author": {"date": now_iso}}, "parents": [{"sha": "p"}]} for i in range(3)]
        if "/commits/" in path:
            return {
                "sha": path.split("/commits/")[-1],
                "commit": {"author": {"date": now_iso}},
                "parents": [{"sha": "p"}],
                "files": [{"filename": p} for p in pr_files],
            }
        if path.endswith("/repos/org/repo"):
            return {"default_branch": "main"}
        return {}

    def _fetch_file(inst, full_name, path, ref):
        calls["file"] += 1
        return files_by_ref.get(ref, {}).get(path)

    return _gh_get, _fetch_file, calls


def _setup_full_pipeline_env(
    monkeypatch,
    *,
    trees_by_ref: dict[str, list[str]],
    files_by_ref: dict[str, dict[str, str]],
    pr_files: list[str],
    telemetry_payload: dict | None = None,
    oasdiff_fn=None,
):
    gh_fn, fetch_fn, calls = _make_github_transport(trees_by_ref, files_by_ref, pr_files)
    monkeypatch.setattr("app.github.client.gh_get", gh_fn)
    monkeypatch.setattr(discovery, "gh_get", gh_fn)
    monkeypatch.setattr(phase1, "gh_get", gh_fn)
    monkeypatch.setattr(phase2, "fetch_file", fetch_fn)

    if oasdiff_fn is not None:
        monkeypatch.setattr(phase2, "count_breaking_changes_detailed", oasdiff_fn)

    saved_runs = []
    completed_checks = []
    monkeypatch.setattr(pipeline.db, "get_repo", lambda full_name: {"id": 42, "installation_id": 99, "full_name": full_name})
    monkeypatch.setattr(pipeline.db, "get_all_dependencies", lambda repo_id: [])
    monkeypatch.setattr(pipeline.db, "add_telemetry", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.db, "save_run", lambda repo_id, pr_num, sha, svc, res: saved_runs.append((svc, res)))
    monkeypatch.setattr(pipeline, "create_check", lambda *a, **kw: 777)
    monkeypatch.setattr(pipeline, "complete_check", lambda inst, full_name, cid, conclusion, title, summary: completed_checks.append((conclusion, title, summary)))
    monkeypatch.setattr(pipeline, "post_pr_comment", lambda *a, **kw: None)

    if telemetry_payload is not None:
        def _fake_sandbox(**kwargs):
            mapped = phase3.map_telemetry_to_phase3_features(telemetry_payload)
            return {
                "sandbox_id": "sbx-stage4",
                "status": "ok",
                "evidence_source": mapped["evidence_source"],
                "evidence_complete": mapped["evidence_complete"] and mapped["evidence_source"] == "instrumented_runtime",
                "error_rate_source": mapped["error_rate_source"],
                "error_rate_complete": mapped["error_rate_complete"],
                "features": mapped["features"],
                "missing_features": mapped["missing_features"],
                "feature_provenance": mapped["feature_provenance"],
                "normalized_spans": mapped["normalized_spans"],
                "trace_metadata": mapped["trace_metadata"],
                "prometheus_metrics": mapped["prometheus_metrics"],
                "docker_container_restart_count": mapped["features"]["pod_restarts"],
                "route_coverage": {"discovered": 2, "tested": 2, "failed": 0},
            }
        monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", _fake_sandbox)
    else:
        monkeypatch.setattr(
            pipeline,
            "run_ephemeral_pr_sandbox",
            lambda **kwargs: {
                "sandbox_id": "sbx-unavail",
                "status": "ok",
                "evidence_source": "static_estimation",
                "evidence_complete": False,
                "error_rate_source": "unavailable",
                "error_rate_complete": False,
                "features": {"max_call_depth": None, "sync_call_count": None, "error_rate_pct": None, "pod_restarts": None},
                "missing_features": ["max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts"],
                "feature_provenance": phase3.map_telemetry_to_phase3_features({})["feature_provenance"],
                "normalized_spans": [],
                "trace_metadata": {},
                "prometheus_metrics": {},
                "docker_container_restart_count": None,
                "route_coverage": {"discovered": 1, "tested": 0, "failed": 0},
            },
        )

    return saved_runs, completed_checks, calls


def _healthy_otel_payload() -> dict:
    return {
        "spans": [
            {
                "traceId": "t1",
                "spanId": "s1",
                "parentSpanId": "",
                "name": "GET /orders",
                "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": 1000000,
                "endTimeUnixNano": 5000000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            },
            {
                "traceId": "t1",
                "spanId": "s2",
                "parentSpanId": "s1",
                "name": "GET http://payments/pay",
                "kind": "SPAN_KIND_CLIENT",
                "startTimeUnixNano": 2000000,
                "endTimeUnixNano": 4000000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            },
        ],
        "prometheus": {
            "error_rate_pct": 0.0,
            "error_rate_origin": "probe_derived",
            "pod_restarts": 0,
            "cpu_spike_pct": None,
            "mem_spike_pct": None,
            "cpu_samples": 0,
            "mem_samples": 0,
        },
    }


_REPO = {"id": 42, "installation_id": 99, "full_name": "org/repo"}


def test_fixture_01_spring_boot_with_openapi_and_compose_low_and_high_risk(monkeypatch):
    trees = {
        "main": ["docker-compose.yml", "orders/Dockerfile", "orders/pom.xml", "orders/openapi.yaml", "orders/src/main/java/App.java"],
        "head1234567": ["docker-compose.yml", "orders/Dockerfile", "orders/pom.xml", "orders/openapi.yaml", "orders/src/main/java/App.java"],
    }
    compose_txt = (
        "services:\n"
        "  gateway:\n"
        "    build: ./gateway\n"
        "    depends_on:\n"
        "      - orders\n"
        "  orders:\n"
        "    build: ./orders\n"
        "    depends_on:\n"
        "      - postgres\n"
        "  postgres:\n"
        "    image: postgres:15\n"
    )
    files = {
        "main": {
            "docker-compose.yml": compose_txt,
            "orders/pom.xml": "<project/>",
            "orders/openapi.yaml": "openapi: 3.0.0\npaths: {}\n",
        },
        "head1234567": {
            "docker-compose.yml": compose_txt,
            "orders/pom.xml": "<project/>",
            "orders/openapi.yaml": "openapi: 3.0.0\npaths: {}\n",
        },
    }
    saved_low, checks_low, _ = _setup_full_pipeline_env(
        monkeypatch,
        trees_by_ref=trees,
        files_by_ref=files,
        pr_files=["orders/src/main/java/App.java"],
        telemetry_payload=_healthy_otel_payload(),
        oasdiff_fn=lambda b, h: {"status": "no_breaking_changes", "count": 0, "messages": [], "error": None},
    )
    pipeline.run_pipeline(_REPO, 10, "head1234567", "main", base_sha="main")
    assert len(saved_low) == 1
    svc, res_low = saved_low[0]
    assert svc == "orders"
    assert res_low["decision"] == "LOW_RISK"
    assert checks_low[-1][0] == "success"
    assert set(MODEL_FEATURES).issubset(res_low["feature_provenance"].keys())
    # Verify postgres was filtered as infra and payments counted as downstream
    assert res_low["features"]["downstream_count"] == 1
    assert res_low["blast_radius"] == 0

    # HIGH_RISK breaking-change variant with Compose consumer -> blast_radius > 0 -> failure
    saved_high, checks_high, _ = _setup_full_pipeline_env(
        monkeypatch,
        trees_by_ref=trees,
        files_by_ref=files,
        pr_files=["orders/src/main/java/App.java"],
        telemetry_payload=_healthy_otel_payload(),
        oasdiff_fn=lambda b, h: {"status": "breaking_changes_found", "count": 2, "messages": ["removed GET /a", "removed DELETE /b"], "error": None},
    )
    pipeline.run_pipeline(_REPO, 10, "head1234567", "main", base_sha="main")
    assert saved_high[0][1]["features"]["api_changes"] == 2
    assert saved_high[0][1]["blast_radius"] == 2
    assert saved_high[0][1]["decision"] == "HIGH_RISK"
    assert checks_high[-1][0] == "failure"


def test_fixtures_02_to_08_cross_stack_matrix_honest_incomplete(monkeypatch):
    cases = [
        ("02_spring_no_openapi", "orders", ["orders/pom.xml", "orders/src/main/java/OrdersApp.java", "orders/src/main/java/Ctrl.java"], {
            "orders/pom.xml": "<project/>",
            "orders/src/main/java/OrdersApp.java": "@SpringBootApplication class OrdersApp {}",
            "orders/src/main/java/Ctrl.java": '@RestController class Ctrl { @GetMapping("/a") void a(){} @DeleteMapping("/b") void b(){} }',
        }, {
            "orders/pom.xml": "<project/>",
            "orders/src/main/java/OrdersApp.java": "@SpringBootApplication class OrdersApp {}",
            "orders/src/main/java/Ctrl.java": '@RestController class Ctrl { @GetMapping("/a") void a(){} }',
        }, 1, "source_inferred"),
        ("03_node_express", "users", ["users/package.json", "users/index.js"], {
            "users/package.json": '{"name":"users","dependencies":{"express":"^4.18.0"}}',
            "users/index.js": 'app.get("/u", fn);\napp.post("/u", () => fetch("http://auth-svc:8080/check"));',
        }, {
            "users/package.json": '{"name":"users","dependencies":{"express":"^4.18.0"}}',
            "users/index.js": 'app.get("/u", fn);',
        }, 1, "source_inferred"),
        ("04_fastapi", "billing", ["billing/requirements.txt", "billing/main.py"], {
            "billing/requirements.txt": "fastapi\n",
            "billing/main.py": '@app.get("/b")\ndef b(): pass\n@app.delete("/b/{id}")\ndef d(): pass',
        }, {
            "billing/requirements.txt": "fastapi\n",
            "billing/main.py": '@app.get("/b")\ndef b(): pass',
        }, 1, "source_inferred"),
        ("05_flask", "catalog", ["catalog/pyproject.toml", "catalog/app.py"], {
            "catalog/pyproject.toml": '[project]\nname="catalog"\ndependencies=["flask"]\n',
            "catalog/app.py": '@app.route("/c", methods=["GET", "POST"])\ndef c(): pass',
        }, {
            "catalog/pyproject.toml": '[project]\nname="catalog"\ndependencies=["flask"]\n',
            "catalog/app.py": '@app.route("/c", methods=["GET"])\ndef c(): pass',
        }, 1, "source_inferred"),
        ("06_go_http", "shipping", ["shipping/go.mod", "shipping/main.go"], {
            "shipping/go.mod": "module example.com/shipping\ngo 1.22\n",
            "shipping/main.go": 'package main\nfunc main(){ r.GET("/s", f); r.POST("/s", f); }',
        }, {
            "shipping/go.mod": "module example.com/shipping\ngo 1.22\n",
            "shipping/main.go": 'package main\nfunc main(){ r.GET("/s", f); }',
        }, 1, "source_inferred"),
        ("07_aspnet_core", "payments", ["payments/Payments.csproj", "payments/Program.cs", "payments/PayController.cs"], {
            "payments/Payments.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
            "payments/Program.cs": "WebApplication.Create().Run();",
            "payments/PayController.cs": '[ApiController]\nclass PayController { [HttpGet("p")] void P(){} [HttpPost("p")] void P2(){} }',
        }, {
            "payments/Payments.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
            "payments/Program.cs": "WebApplication.Create().Run();",
            "payments/PayController.cs": '[ApiController]\nclass PayController { [HttpGet("p")] void P(){} }',
        }, 1, "source_inferred"),
        ("08_generic_unknown", "custom", ["docker-compose.yml", "custom/Dockerfile", "custom/README.md"], {
            "docker-compose.yml": "services:\n  custom:\n    build: ./custom\n",
            "custom/Dockerfile": "FROM scratch\n",
            "custom/README.md": "custom binary",
        }, {
            "docker-compose.yml": "services:\n  custom:\n    build: ./custom\n",
            "custom/Dockerfile": "FROM scratch\n",
            "custom/README.md": "custom binary v2",
        }, 0, "missing"),
    ]

    for case_id, svc_name, tree_paths, base_files, head_files, expected_api_changes, expected_spec_status in cases:
        saved, checks, _ = _setup_full_pipeline_env(
            monkeypatch,
            trees_by_ref={"main": tree_paths, "head1234567": tree_paths},
            files_by_ref={"main": base_files, "head1234567": head_files},
            pr_files=[tree_paths[-1]],
            telemetry_payload=None,
        )
        pipeline.run_pipeline(_REPO, 10, "head1234567", "main", base_sha="main")
        assert len(saved) == 1, f"{case_id}: expected 1 saved run"
        svc, res = saved[0]
        assert svc == svc_name, f"{case_id}: wrong service"
        assert res["decision"] == "INCOMPLETE", f"{case_id}: expected INCOMPLETE"
        assert checks[-1][0] == "failure", f"{case_id}: INCOMPLETE must map to failure"
        assert res["features"]["api_changes"] == expected_api_changes, f"{case_id}: api_changes mismatch"
        assert res["feature_provenance"]["api_changes"]["source"] == ("source_inferred" if expected_spec_status == "source_inferred" else "unavailable")
        assert res["feature_provenance"]["pod_restarts"]["status"] == "unavailable"


def test_fixture_09_nested_monorepo_mixed_stacks_and_cache_isolation(monkeypatch):
    trees = {
        "main": [
            "services/orders/pom.xml",
            "services/orders/src/main/java/OrdersApp.java",
            "services/billing/requirements.txt",
            "services/billing/app.py",
        ],
        "head1234567": [
            "services/orders/pom.xml",
            "services/orders/src/main/java/OrdersApp.java",
            "services/billing/requirements.txt",
            "services/billing/app.py",
        ],
    }
    files = {
        "main": {
            "services/orders/pom.xml": "<project/>",
            "services/orders/src/main/java/OrdersApp.java": "@SpringBootApplication class OrdersApp {}",
            "services/billing/requirements.txt": "fastapi\n",
            "services/billing/app.py": '@app.get("/bill")\ndef b(): pass',
        },
        "head1234567": {
            "services/orders/pom.xml": "<project/>",
            "services/orders/src/main/java/OrdersApp.java": "@SpringBootApplication class OrdersApp {}",
            "services/billing/requirements.txt": "fastapi\n",
            "services/billing/app.py": '@app.get("/bill")\ndef b(): pass',
        },
    }
    saved, checks, calls = _setup_full_pipeline_env(
        monkeypatch,
        trees_by_ref=trees,
        files_by_ref=files,
        pr_files=["services/orders/src/main/java/OrdersApp.java", "services/billing/app.py"],
        telemetry_payload=_healthy_otel_payload(),
    )
    pipeline.run_pipeline(_REPO, 10, "head1234567", "main", base_sha="main")
    svcs = [s for s, _ in saved]
    assert sorted(svcs) == ["services/billing", "services/orders"]
    assert len(svcs) == len(set(svcs))  # no duplicate services
    assert checks[-1][0] == "failure"  # missing OpenAPI/Compose -> INCOMPLETE -> failure
    # Verify RepoScanCache prevented redundant tree calls across both services
    assert calls["tree"] <= 6


def test_fixture_10_non_k8s_local_process_and_runtime_semantic_isolation(tmp_path):
    svc_dir = tmp_path / "local_py"
    svc_dir.mkdir()
    (svc_dir / "app.py").write_text(
        "import os\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        code = 500 if self.path == '/fail' else 200\n"
        "        self.send_response(code)\n"
        "        self.end_headers()\n"
        "        self.wfile.write(b'ok')\n"
        "    def log_message(self, *args): pass\n"
        "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n",
        encoding="utf-8",
    )
    res = phase3._run_local_process_sandbox(str(svc_dir), "local_py")
    assert res is not None
    assert res["probe_error_rate_pct"] == 0.0
    assert res["process_restart_count"] == 0
    mapped = phase3.map_telemetry_to_phase3_features(res)
    # Process restart count must NEVER become Kubernetes pod_restarts
    assert mapped["feature_provenance"]["pod_restarts"]["status"] == "unavailable"
    assert mapped["features"]["pod_restarts"] == 0
    # Missing traces must remain unavailable
    assert mapped["feature_provenance"]["max_call_depth"]["status"] == "unavailable"
    assert mapped["feature_provenance"]["sync_call_count"]["status"] == "unavailable"


def test_semantic_integrity_error_rate_api_deps_and_provenance():
    # 1. Error rate: 0 tested probes must NOT produce 0%
    zero_probe = phase3.map_telemetry_to_phase3_features({"prometheus": {"error_rate_origin": "unavailable"}})
    assert zero_probe["features"]["error_rate_pct"] is None
    assert zero_probe["error_rate_complete"] is False

    # 2. Provenance precedence & conflict preservation
    c1 = make_provenance("api_changes", 2, source="source_inferred", method="adapter", is_static_proxy=True)
    c2 = make_provenance("api_changes", 0, source="openapi_verified", method="oasdiff")
    resolved = resolve_feature_provenance("api_changes", [c1, c2])
    assert resolved.source == "openapi_verified"
    assert resolved.value == 0
    assert len(resolved.conflicts) >= 1

    # 3. RepoScanCache invalidation by ref
    cache = RepoScanCache()
    tree_calls = []
    cache.get_tree("org/repo", "sha1", lambda: (tree_calls.append("sha1") or ["a.py"]))
    cache.get_tree("org/repo", "sha1", lambda: (tree_calls.append("sha1-dup") or ["a.py"]))
    cache.get_tree("org/repo", "sha2", lambda: (tree_calls.append("sha2") or ["a.py", "b.py"]))
    assert tree_calls == ["sha1", "sha2"]


def test_production_ml_contract_and_governance_invariants():
    assert MODEL_PATH.replace("\\", "/").endswith("models/logistic_regression.joblib")
    assert THRESHOLD == 40.5
    assert list(MODEL_FEATURES) == [
        "commit_freq", "co_deploy_rate", "coupling_index",
        "api_changes", "downstream_count", "blast_radius",
        "max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts",
    ]
    assert isinstance(scorer._model, Pipeline)
    assert isinstance(scorer._model.steps[0][1], StandardScaler)
    assert isinstance(scorer._model.steps[-1][1], LogisticRegression)
    src = inspect.getsource(scorer)
    assert "MinMaxScaler" not in src
    assert "xgboost" not in src.lower()

    # Governance: no duplicate overrides, INCOMPLETE -> failure, execution_failed -> HIGH_RISK + failure
    p1_ok = {"commit_freq": 1, "co_deploy_rate": 0.0, "coupling_index": 0.0, "evidence": {"history_status": "ok", "history_complete": True}}
    p2_incomp = {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "spec_status": "source_inferred", "blast_radius_evidence_complete": False}
    res_incomp = pipeline.evaluate_service_risk(p1_ok, p2_incomp, {k: 0 for k in MODEL_FEATURES}, evidence_complete=True, execution_failed=False)
    assert res_incomp["decision"] == "INCOMPLETE"
    assert res_incomp["governance_overrides"].count("phase2_incomplete_spec_evidence") == 1
    conc, _ = classify_check_outcome(res_incomp)
    assert conc == "failure"

    p2_ok = {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "spec_status": "no_breaking_changes", "blast_radius_evidence_complete": True}
    res_exec_fail = pipeline.evaluate_service_risk(p1_ok, p2_ok, {k: 0 for k in MODEL_FEATURES}, evidence_complete=False, execution_failed=True)
    assert res_exec_fail["decision"] == "HIGH_RISK"
    conc_fail, _ = classify_check_outcome(res_exec_fail)
    assert conc_fail == "failure"
