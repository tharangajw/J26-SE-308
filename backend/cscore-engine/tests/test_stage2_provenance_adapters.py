"""Stage 2 tests: FeatureProvenance, RepoScanCache, AdapterRegistry, and 6 technology adapters."""
import pytest

from app.core import config
from app.core.provenance import (
    FeatureProvenance,
    RepoScanCache,
    make_provenance,
    resolve_feature_provenance,
)
from app.phases.adapters import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry, TechAdapter


def test_feature_provenance_precedence_conflicts_and_no_zero_fabrication():
    # Unavailable candidates never become 0
    unavail = resolve_feature_provenance(
        "error_rate_pct",
        [
            make_provenance("error_rate_pct", None, source="probe_derived", method="http_probe", fallback_reason="0 probes"),
            make_provenance("error_rate_pct", None, source="runtime_otel", method="otel", fallback_reason="no server spans"),
        ],
    )
    assert unavail.value is None
    assert unavail.source == "unavailable"
    assert unavail.status == "unavailable"
    assert "0 probes" in (unavail.fallback_reason or "")

    # Higher precedence wins and numeric disagreement is recorded in conflicts
    c_static = make_provenance("sync_call_count", 4, source="static_call_graph", method="ast", is_static_proxy=True)
    c_runtime = make_provenance("sync_call_count", 2, source="runtime_otel", method="otel_spans", is_static_proxy=False)
    resolved = resolve_feature_provenance("sync_call_count", [c_static, c_runtime])
    assert isinstance(resolved, FeatureProvenance)
    assert resolved.value == 2
    assert resolved.source == "runtime_otel"
    assert resolved.is_static_proxy is False
    assert resolved.status == "conflict"
    assert resolved.conflicts == ["static_call_graph=4 != runtime_otel=2"]


def test_repo_scan_cache_avoids_duplicate_fetches():
    cache = RepoScanCache()
    tree_calls = 0
    file_calls = 0

    def fetch_tree():
        nonlocal tree_calls
        tree_calls += 1
        return ["orders/pom.xml", "orders/src/Controller.java"]

    def fetch_file():
        nonlocal file_calls
        file_calls += 1
        return "class Controller {}"

    t1 = cache.get_tree("org/repo", "sha1", fetch_tree)
    t2 = cache.get_tree("org/repo", "sha1", fetch_tree)
    f1 = cache.get_file("org/repo", "sha1", "orders/src/Controller.java", fetch_file)
    f2 = cache.get_file("org/repo", "sha1", "orders/src/Controller.java", fetch_file)

    assert t1 == t2
    assert f1 == f2 == "class Controller {}"
    assert tree_calls == 1
    assert file_calls == 1


@pytest.mark.parametrize(
    "expected_id,paths,files,expected_routes,expected_dep,expected_calls_min",
    [
        (
            "java_spring",
            ["orders/pom.xml", "orders/OrderController.java"],
            {"orders/OrderController.java": '@RestController\npublic class OrderController {\n  @GetMapping("/orders")\n  public String list() { return restTemplate.getForObject("http://payments:8080/pay", String.class); }\n}'},
            1,
            "payments",
            1,
        ),
        (
            "node_js",
            ["gateway/package.json", "gateway/index.js"],
            {"gateway/index.js": 'const axios = require("axios");\napp.get("/health", (req, res) => {});\napp.post("/checkout", (req, res) => axios.post("http://orders:8080/orders"));'},
            2,
            "orders",
            1,
        ),
        (
            "python_web",
            ["billing/requirements.txt", "billing/app.py"],
            {"billing/app.py": '@app.get("/invoices")\ndef list_inv():\n    return requests.get("http://orders:8080/orders").json()'},
            1,
            "orders",
            1,
        ),
        (
            "go_web",
            ["inventory/go.mod", "inventory/main.go"],
            {"inventory/main.go": 'package main\nfunc main() {\n  r.GET("/stock", handler)\n  http.Get("http://orders:8080/orders")\n}'},
            1,
            "orders",
            1,
        ),
        (
            "dotnet",
            ["shipping/Shipping.csproj", "shipping/Program.cs"],
            {"shipping/Program.cs": 'app.MapGet("/shipments", () => client.GetAsync("http://orders:8080/orders"));'},
            1,
            "orders",
            1,
        ),
        (
            "generic",
            ["legacy-elixir/mix.exs", "legacy-elixir/app.ex"],
            {"legacy-elixir/app.ex": 'defmodule Legacy do\n  @url "http://orders:8080/orders"\nend'},
            0,
            "orders",
            1,
        ),
    ],
)
def test_adapter_registry_detects_all_stacks_and_generic_fallback(
    expected_id, paths, files, expected_routes, expected_dep, expected_calls_min
):
    """Verify all 6 adapters work without OpenAPI, Dockerfile, Docker Compose, or Kubernetes."""
    out = DEFAULT_ADAPTER_REGISTRY.collect_static_evidence(
        service_name="svc",
        file_paths=paths,
        file_contents=files,
        known_services={"svc", "orders", "payments"},
    )
    assert out["match"].adapter_id == expected_id
    assert out["routes"].route_count == expected_routes
    assert out["routes"].is_static_proxy is True
    assert any(e["provider"] == expected_dep for e in out["dependencies"].edges)
    assert out["static_calls"].sync_call_count_est >= expected_calls_min
    assert out["static_calls"].is_static_proxy is True
    assert out["provenance"]["static_sync_call_est"]["is_static_proxy"] is True
    assert out["provenance"]["static_call_depth_est"]["is_static_proxy"] is True


def test_adapter_registry_isolates_failing_collector_and_preserves_ml_contract():
    class BrokenRouteAdapter(TechAdapter):
        adapter_id = "broken"
        def detect(self, file_paths, file_contents=None, service_dir="."):
            from app.phases.adapters.base import AdapterMatch
            return AdapterMatch(adapter_id=self.adapter_id, language="unknown", framework="broken", confidence="low")
        def extract_routes(self, files):
            raise RuntimeError("parser crash")
        def extract_dependencies(self, files, service_name, known_services=None):
            from app.phases.adapters.base import DependencyEvidence
            return DependencyEvidence(edges=[{"consumer": service_name, "provider": "orders"}])
        def extract_static_calls(self, files):
            from app.phases.adapters.base import StaticCallEvidence
            return StaticCallEvidence(sync_call_count_est=1, max_call_depth_est=2)

    reg = AdapterRegistry([BrokenRouteAdapter()])
    out = reg.collect_static_evidence(
        service_name="svc",
        file_paths=["a.txt"],
        file_contents={"a.txt": "ok"},
        known_services={"svc", "orders"},
    )
    assert any("Route extraction failed" in lim for lim in out["limitations"])
    assert out["dependencies"].edges[0]["provider"] == "orders"
    assert out["static_calls"].sync_call_count_est == 1
    # Production ML contract remains untouched
    assert config.THRESHOLD == 40.5
    assert len(config.MODEL_FEATURES) == 10
