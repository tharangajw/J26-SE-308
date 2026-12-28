"""Stage 3 integration tests: Universal Evidence Pipeline Integration.

Tests real discovery, Phase 1, Phase 2, Phase 3, and pipeline/governance wiring
across multiple technology stacks, nested monorepos, Kubernetes-without-Compose,
and non-Kubernetes local process runtime probing.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import MODEL_FEATURES, THRESHOLD
from app.core.provenance import RepoScanCache
from app.github.checks import classify_check_outcome
from app.phases import discovery, phase1, phase2, phase3
from app.services import pipeline


def _make_tree_responder(trees_by_ref: dict[str, list[str]]):
    def _gh_get(inst, path, params=None):
        ref = (params or {}).get("ref") or next(iter(trees_by_ref.keys()), "base")
        if "/git/trees/" in path:
            t_ref = path.split("/git/trees/")[-1]
            return {
                "tree": [{"type": "blob", "path": p} for p in trees_by_ref.get(t_ref, [])],
                "truncated": False,
            }
        if "/contents" in path:
            prefix = path.split("/contents", 1)[-1].lstrip("/")
            tree = trees_by_ref.get(ref, [])
            seen_names: set[str] = set()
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
                if first in seen_names:
                    continue
                seen_names.add(first)
                entries.append({
                    "type": "dir" if "/" in rest else "file",
                    "name": first,
                    "path": f"{prefix}/{first}" if prefix else first,
                })
            return entries
        if path.endswith("/repos/org/repo"):
            return {"default_branch": "main"}
        return {}

    return _gh_get


def _make_file_fetcher(files_by_ref: dict[str, dict[str, str]]):
    def _fetch(inst, full_name, path, ref):
        return files_by_ref.get(ref, {}).get(path)

    return _fetch


def _patch_phase2_github(monkeypatch, trees_by_ref, files_by_ref):
    gh_fn = _make_tree_responder(trees_by_ref)
    fetch_fn = _make_file_fetcher(files_by_ref)
    monkeypatch.setattr("app.github.client.gh_get", gh_fn)
    if hasattr(discovery, "gh_get"):
        monkeypatch.setattr(discovery, "gh_get", gh_fn)
    monkeypatch.setattr(phase2, "fetch_file", fetch_fn)


def test_spring_boot_without_openapi_or_dockerfile(monkeypatch):
    trees = {
        "base": ["orders/pom.xml", "orders/src/main/java/OrdersApp.java", "orders/src/main/java/OrderController.java"],
        "head": ["orders/pom.xml", "orders/src/main/java/OrdersApp.java", "orders/src/main/java/OrderController.java"],
    }
    files = {
        "base": {
            "orders/pom.xml": "<project><artifactId>orders</artifactId></project>",
            "orders/src/main/java/OrdersApp.java": "@SpringBootApplication public class OrdersApp {}",
            "orders/src/main/java/OrderController.java": (
                '@RestController\n@RequestMapping("/api/orders")\n'
                'public class OrderController {\n'
                '  @GetMapping("/{id}") public String get() { return "ok"; }\n'
                '  @DeleteMapping("/{id}") public void del() {}\n'
                '}'
            ),
        },
        "head": {
            "orders/pom.xml": "<project><artifactId>orders</artifactId></project>",
            "orders/src/main/java/OrdersApp.java": "@SpringBootApplication public class OrdersApp {}",
            "orders/src/main/java/OrderController.java": (
                '@RestController\n@RequestMapping("/api/orders")\n'
                'public class OrderController {\n'
                '  @GetMapping("/{id}") public String get() { return "ok"; }\n'
                '}'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=1, scan_cache=cache)
    assert "orders" in disc["confirmed_services"]
    assert disc["detected_adapters"]["orders"]["adapter_id"] == "java_spring"

    p2 = phase2.get_phase2_features(1, "org/repo", "orders", 1, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 1
    assert p2["feature_provenance"]["api_changes"]["source"] == "source_inferred"
    assert p2["feature_provenance"]["api_changes"]["is_static_proxy"] is True


def test_nodejs_express_without_openapi_or_compose(monkeypatch):
    trees = {
        "base": ["users/package.json", "users/src/index.js"],
        "head": ["users/package.json", "users/src/index.js"],
    }
    files = {
        "base": {
            "users/package.json": '{"name":"users","dependencies":{"express":"^4.18.0"}}',
            "users/src/index.js": (
                'const express = require("express");\n'
                'const app = express();\n'
                'app.get("/users", (req, res) => res.json([]));\n'
                'app.post("/users", (req, res) => fetch("http://auth-service:8080/verify"));\n'
            ),
        },
        "head": {
            "users/package.json": '{"name":"users","dependencies":{"express":"^4.18.0"}}',
            "users/src/index.js": (
                'const express = require("express");\n'
                'const app = express();\n'
                'app.get("/users", (req, res) => res.json([]));\n'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=2, scan_cache=cache)
    assert "users" in disc["confirmed_services"]
    assert disc["detected_adapters"]["users"]["adapter_id"] == "node_js"

    p2 = phase2.get_phase2_features(1, "org/repo", "users", 2, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 1
    assert p2["confirmed_consumer_count"] == 0


def test_fastapi_without_docker(monkeypatch):
    trees = {
        "base": ["billing/requirements.txt", "billing/main.py"],
        "head": ["billing/requirements.txt", "billing/main.py"],
    }
    files = {
        "base": {
            "billing/requirements.txt": "fastapi==0.110.0\nuvicorn\n",
            "billing/main.py": (
                'from fastapi import FastAPI\nimport httpx\napp = FastAPI()\n'
                '@app.get("/invoices")\ndef list_inv(): return []\n'
                '@app.delete("/invoices/{id}")\ndef del_inv(id: str): return httpx.get("http://ledger:8000/x")\n'
            ),
        },
        "head": {
            "billing/requirements.txt": "fastapi==0.110.0\nuvicorn\n",
            "billing/main.py": (
                'from fastapi import FastAPI\napp = FastAPI()\n'
                '@app.get("/invoices")\ndef list_inv(): return []\n'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=3, scan_cache=cache)
    assert "billing" in disc["confirmed_services"]
    assert disc["detected_adapters"]["billing"]["adapter_id"] == "python_web"

    p2 = phase2.get_phase2_features(1, "org/repo", "billing", 3, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 1
    assert any(d["provider"] == "ledger" for d in p2["dependency_evidence"]["adapter_dependencies"]) or p2["dependency_evidence"]["adapter_dependencies"] == []


def test_flask_without_api_spec(monkeypatch):
    trees = {
        "base": ["catalog/pyproject.toml", "catalog/app.py"],
        "head": ["catalog/pyproject.toml", "catalog/app.py"],
    }
    files = {
        "base": {
            "catalog/pyproject.toml": '[project]\nname = "catalog"\ndependencies = ["flask"]\n',
            "catalog/app.py": (
                'from flask import Flask\napp = Flask(__name__)\n'
                '@app.route("/items", methods=["GET", "POST"])\ndef items(): return "ok"\n'
            ),
        },
        "head": {
            "catalog/pyproject.toml": '[project]\nname = "catalog"\ndependencies = ["flask"]\n',
            "catalog/app.py": (
                'from flask import Flask\napp = Flask(__name__)\n'
                '@app.route("/items", methods=["GET"])\ndef items(): return "ok"\n'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=4, scan_cache=cache)
    assert "catalog" in disc["confirmed_services"]

    p2 = phase2.get_phase2_features(1, "org/repo", "catalog", 4, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] >= 1


def test_go_without_docker_compose(monkeypatch):
    trees = {
        "base": ["shipping/go.mod", "shipping/main.go"],
        "head": ["shipping/go.mod", "shipping/main.go"],
    }
    files = {
        "base": {
            "shipping/go.mod": "module example.com/shipping\ngo 1.22\n",
            "shipping/main.go": (
                'package main\nfunc main() {\n'
                '  r.GET("/shipments", listShipments)\n'
                '  r.POST("/shipments", createShipment)\n'
                '}\n'
            ),
        },
        "head": {
            "shipping/go.mod": "module example.com/shipping\ngo 1.22\n",
            "shipping/main.go": (
                'package main\nfunc main() {\n'
                '  r.GET("/shipments", listShipments)\n'
                '}\n'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=5, scan_cache=cache)
    assert "shipping" in disc["confirmed_services"]
    assert disc["detected_adapters"]["shipping"]["adapter_id"] == "go_web"

    p2 = phase2.get_phase2_features(1, "org/repo", "shipping", 5, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 1


def test_dotnet_without_openapi(monkeypatch):
    trees = {
        "base": ["payments/Payments.csproj", "payments/Program.cs", "payments/Controllers/PayController.cs"],
        "head": ["payments/Payments.csproj", "payments/Program.cs", "payments/Controllers/PayController.cs"],
    }
    files = {
        "base": {
            "payments/Payments.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
            "payments/Program.cs": "var app = WebApplication.Create(); app.Run();",
            "payments/Controllers/PayController.cs": (
                '[ApiController]\n[Route("api/pay")]\n'
                'public class PayController {\n'
                '  [HttpGet("status")] public string Status() => "ok";\n'
                '  [HttpPost("charge")] public string Charge() => "ok";\n'
                '}'
            ),
        },
        "head": {
            "payments/Payments.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
            "payments/Program.cs": "var app = WebApplication.Create(); app.Run();",
            "payments/Controllers/PayController.cs": (
                '[ApiController]\n[Route("api/pay")]\n'
                'public class PayController {\n'
                '  [HttpGet("status")] public string Status() => "ok";\n'
                '}'
            ),
        },
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=6, scan_cache=cache)
    assert "payments" in disc["confirmed_services"]
    assert disc["detected_adapters"]["payments"]["adapter_id"] == "dotnet"

    p2 = phase2.get_phase2_features(1, "org/repo", "payments", 6, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "source_inferred"
    assert p2["api_changes"] == 1


def test_unknown_technology_generic_fallback_and_cache(monkeypatch):
    trees = {
        "base": ["custom-svc/custom.ext", "custom-svc/routes.conf"],
        "head": ["custom-svc/custom.ext", "custom-svc/routes.conf"],
    }
    files = {
        "base": {"custom-svc/routes.conf": "GET /ping"},
        "head": {"custom-svc/routes.conf": "GET /ping"},
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=7, scan_cache=cache)
    # Unknown technology without manifest/entrypoint is uncertain, never falsely promoted
    assert "custom-svc" in disc["uncertain_directories"]

    p2 = phase2.get_phase2_features(1, "org/repo", "custom-svc", 7, "main", "head", base_sha="base", scan_cache=cache)
    assert p2["spec_status"] == "missing"
    assert p2["blast_radius_evidence_complete"] is False
    assert p2["feature_provenance"]["api_changes"]["status"] == "unavailable"


def test_nested_monorepo_multiple_services(monkeypatch):
    trees = {
        "base": [
            "services/orders/package.json",
            "services/orders/index.js",
            "services/billing/requirements.txt",
            "services/billing/app.py",
        ],
    }
    files = {
        "base": {
            "services/orders/package.json": '{"name":"orders"}',
            "services/orders/index.js": 'app.get("/orders", () => {})',
            "services/billing/requirements.txt": "fastapi\n",
            "services/billing/app.py": '@app.get("/bill")\ndef bill(): pass',
        }
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    disc = discovery.discover_services(1, "org/repo", ref="base", repo_id=8, scan_cache=cache)
    assert "services/orders" in disc["confirmed_services"]
    assert "services/billing" in disc["confirmed_services"]
    assert phase1.service_of("services/orders/src/routes.js", disc["confirmed_services"]) == "services/orders"
    assert phase1.service_of("services/billing/app.py", disc["confirmed_services"]) == "services/billing"


def test_kubernetes_without_docker_compose(monkeypatch):
    trees = {
        "head": [
            "k8s/orders-deployment.yaml",
            "k8s/payments-deployment.yaml",
        ]
    }
    files = {
        "head": {
            "k8s/orders-deployment.yaml": (
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: orders\n"
                "spec:\n  template:\n    spec:\n      containers:\n      - name: orders\n"
                "        env:\n        - name: PAYMENTS_URL\n          value: http://payments:8080\n"
                "        - name: DB_URL\n          value: postgres://postgres:5432/db\n"
            ),
            "k8s/payments-deployment.yaml": (
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: payments\n"
                "spec:\n  template:\n    spec:\n      containers:\n      - name: payments\n"
            ),
        }
    }
    _patch_phase2_github(monkeypatch, trees, files)
    cache = RepoScanCache()

    dep_res = phase2.discover_dependencies_detailed(1, "org/repo", repo_id=9, ref="head", persist=False, scan_cache=cache)
    assert dep_res["status"] == "complete"
    assert dep_res["discovered_count"] == 1
    assert dep_res["edges"][0]["consumer"] == "orders"
    assert dep_res["edges"][0]["provider"] == "payments"
    assert dep_res["edges"][0]["evidence_type"] == "k8s_env_ref"
    assert "postgres" in dep_res["filtered_infrastructure"]


def test_non_k8s_local_process_runtime_and_strict_blocking(tmp_path):
    svc_dir = tmp_path / "mini_svc"
    svc_dir.mkdir()
    (svc_dir / "app.py").write_text(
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
    res = phase3._run_local_process_sandbox(str(svc_dir), "mini_svc")
    assert res is not None
    assert res["evidence_source"] == "local_process_probe"
    assert res["probe_error_rate_pct"] == 0.0
    assert res["route_coverage"]["tested"] >= 1
    assert res["process_restart_count"] == 0

    mapped = phase3.map_telemetry_to_phase3_features(res)
    # Process restart count must NOT be substituted for Kubernetes pod_restarts
    assert mapped["feature_provenance"]["pod_restarts"]["status"] == "unavailable"
    assert mapped["feature_provenance"]["error_rate_pct"]["source"] == "probe_derived"
    assert mapped["evidence_complete"] is False

    # Stage 1 strict blocking + ML contract integrity
    assert THRESHOLD == 40.5
    assert list(MODEL_FEATURES) == [
        "commit_freq", "co_deploy_rate", "coupling_index",
        "api_changes", "downstream_count", "blast_radius",
        "max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts",
    ]
    eval_res = pipeline.evaluate_service_risk(
        {"commit_freq": 2, "co_deploy_rate": 0.1, "coupling_index": 0.2, "evidence": {"history_status": "ok", "history_complete": True}},
        {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "spec_status": "no_breaking_changes", "blast_radius_evidence_complete": True},
        {k: 0 for k in MODEL_FEATURES},
        evidence_complete=False,
        execution_failed=False,
    )
    assert eval_res["decision"] == "INCOMPLETE"
    conclusion, _ = classify_check_outcome(eval_res)
    assert conclusion == "failure"
