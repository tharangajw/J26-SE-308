"""Regression tests for P1 Phase 2 Spring Boot source-code API inventory fallback."""
import json
from unittest.mock import patch

from app.core import db
from app.core.config import FEATURE_NAMES, MODEL_FEATURES, THRESHOLD
from app.phases import phase2
from app.phases import runner_phase3 as backend_rp3
from app.services import pipeline


def test_spring_boot_class_method_mappings_and_all_http_methods():
    """Req 2, 3, 4, 9: Class+method paths, all HTTP mappings, multiple paths, and deduplication."""
    files = {
        "visits-service/src/main/java/VisitController.java": """
        @RestController
        @RequestMapping({"/owners", "/api/owners"})
        public class VisitController {
            @GetMapping("/{ownerId}/visits")
            public List<Visit> list(@PathVariable("ownerId") int ownerId) { return null; }

            @PostMapping("/{ownerId}/visits")
            public Visit create(@PathVariable int ownerId, @RequestBody CreateVisitDto body) { return null; }

            @PutMapping("/visits/{id}")
            public Visit replace(@PathVariable int id) { return null; }

            @DeleteMapping("/visits/{id}")
            public void remove(@PathVariable int id) {}

            @PatchMapping("/visits/{id}")
            public Visit patch(@PathVariable int id) { return null; }

            @RequestMapping(value = "/visits/status", method = RequestMethod.GET)
            public String status() { return "ok"; }

            // Duplicate mapping for same route must deduplicate
            @RequestMapping(path = "/visits/status", method = RequestMethod.GET)
            public String statusAlias() { return "ok"; }
        }
        """
    }
    inv = phase2.extract_spring_boot_api_inventory(files)
    assert inv["controllers_examined"] == 1
    assert inv["unsupported_patterns"] == []
    keys = {(r["method"], r["path"]) for r in inv["routes"]}
    assert ("GET", "/owners/{ownerId}/visits") in keys
    assert ("GET", "/api/owners/{ownerId}/visits") in keys
    assert ("POST", "/owners/{ownerId}/visits") in keys
    assert ("PUT", "/owners/visits/{id}") in keys
    assert ("DELETE", "/owners/visits/{id}") in keys
    assert ("PATCH", "/owners/visits/{id}") in keys
    assert ("GET", "/owners/visits/status") in keys
    # 7 distinct (method, path) * 2 class prefixes = 12? Wait: 6 distinct methods/paths * 2 prefixes = 12 routes (duplicate deduplicated)
    assert inv["route_count"] == 12


def test_base_vs_head_endpoint_removal_method_path_param_changes_and_additive():
    """Req 5, 6, 7, 8, 10: Endpoint removal, method change, path change, required param removal, and additive endpoints."""
    base_files = {
        "svc/OwnerController.java": """
        @RestController
        @RequestMapping("/owners")
        public class OwnerController {
            @GetMapping("/{id}")
            public Owner get(@PathVariable int id, @RequestParam String filter) { return null; }
            @PostMapping("/create")
            public Owner create(@RequestBody CreateOwnerV1 body) { return null; }
            @DeleteMapping("/item/{id}")
            public void delete(@PathVariable int id) {}
        }
        """
    }
    head_files = {
        "svc/OwnerController.java": """
        @RestController
        @RequestMapping("/owners")
        public class OwnerController {
            // Required @RequestParam 'filter' removed -> breaking
            @GetMapping("/{id}")
            public Owner get(@PathVariable int id) { return null; }
            // Method changed POST -> PUT -> breaking
            @PutMapping("/create")
            public Owner create(@RequestBody CreateOwnerV1 body) { return null; }
            // Path changed /{id} -> /remove/{id} -> breaking
            @DeleteMapping("/remove/{id}")
            public void delete(@PathVariable int id) {}
            // Additive endpoint -> NOT breaking
            @GetMapping("/health-info")
            public String info() { return "ok"; }
        }
        """
    }
    base_inv = phase2.extract_spring_boot_api_inventory(base_files)
    head_inv = phase2.extract_spring_boot_api_inventory(head_files)
    diff = phase2.compare_api_inventories(base_inv, head_inv)
    assert diff["api_changes"] == 3
    msgs = "\n".join(diff["breaking_messages"])
    assert "Required parameter 'filter' removed" in msgs
    assert "HTTP method removed/changed for '/owners/create'" in msgs
    assert "Endpoint removed or path changed: 'DELETE /owners/item/{id}'" in msgs
    assert "health-info" not in msgs

    # Purely additive PR -> 0 breaking changes
    head_additive = {
        "svc/OwnerController.java": base_files["svc/OwnerController.java"] + '\n@RestController class Extra { @GetMapping("/owners/extra") public String extra() { return "x"; } }\n'
    }
    diff_add = phase2.compare_api_inventories(base_inv, phase2.extract_spring_boot_api_inventory(head_additive))
    assert diff_add["api_changes"] == 0


def test_unsupported_dynamic_routes_and_missing_spec_never_verified_zero(monkeypatch, tmp_path):
    """Req 11, 12, 13, 14: Dynamic routes yield source_inferred_partial; missing spec + missing source stays INCOMPLETE -> neutral."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "p2fb.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)

    # Dynamic RouterFunction -> source_inferred_partial
    dyn_files = {
        "visits-service/RouterCfg.java": """
        @Configuration
        public class RouterCfg {
            public RouterFunction<?> routes() { return null; }
        }
        """
    }
    monkeypatch.setattr(phase2, "fetch_file", lambda inst, fn, path, ref: dyn_files.get(path))
    monkeypatch.setattr(phase2, "_list_service_controller_files", lambda inst, fn, svc, ref: list(dyn_files.keys()))
    res_partial = phase2.get_phase2_features(1, "tharangajw/spring-petclinic-microservices", "visits-service", repo["id"], "main", "sha-dyn", base_sha="b" * 40)
    assert res_partial["spec_status"] == "source_inferred_partial"
    assert res_partial["blast_radius_evidence_complete"] is False
    assert res_partial["api_evidence_metadata"]["unsupported_patterns"]

    # Missing OpenAPI and no controllers -> spec_status='missing', never verified LOW_RISK
    monkeypatch.setattr(phase2, "_list_service_controller_files", lambda inst, fn, svc, ref: [])
    res_missing = phase2.get_phase2_features(1, "tharangajw/spring-petclinic-microservices", "visits-service", repo["id"], "main", "sha-miss", base_sha="b" * 40)
    assert res_missing["spec_status"] == "missing"
    assert res_missing["blast_radius_evidence_complete"] is False

    # Pipeline & runner map missing/source_inferred_partial to INCOMPLETE -> neutral
    monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {"confirmed_services": ["visits-service"], "discovery_status": "complete", "limitations": []})
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["visits-service"])
    monkeypatch.setattr(pipeline, "collect_repo_history", lambda *a, **kw: {})
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {"commit_freq": 5.0, "co_deploy_rate": 0.2, "coupling_index": 0.2})
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: res_partial)
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime", "evidence_complete": True,
        "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {}, "error_rate_source": "probe_derived", "error_rate_complete": True,
    })
    monkeypatch.setattr(pipeline, "_safe_create_check", lambda *a, **kw: (321, None))
    checks = []
    monkeypatch.setattr(pipeline, "_safe_complete_check", lambda *a, **kw: (checks.append(a) or (True, None)))
    pipeline.run_pipeline(db.get_repo("tharangajw/spring-petclinic-microservices"), 99, "sha99", "main")
    assert checks[0][3] == "neutral"
    assert "source_inferred_partial" in checks[0][5]


def test_multiservice_phase2_isolation_and_contract_preserved(monkeypatch, tmp_path):
    """Req 15, 16, 17: Multi-service Phase 2 results stay isolated and model/scaler/threshold contract is untouched."""
    assert THRESHOLD == 28.9
    assert len(MODEL_FEATURES) == 10
    assert FEATURE_NAMES[2:4] == ["api_changes", "downstream_count"]

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "p2ms.db"))
    db.init_db()
    repo = db.add_repo("tharangajw/spring-petclinic-microservices", installation_id=1)
    for jid, svc in (("j-p2-a", "customers-service"), ("j-p2-b", "visits-service")):
        db.create_runner_job(
            job_id=jid, repo_id=repo["id"], repo_full_name="tharangajw/spring-petclinic-microservices",
            installation_id=1, pr_number=30, head_sha="a" * 40, service_name=svc,
            check_id=888, batch_id="batch-p2-ms", status="dispatched",
        )

    def _p2_for(inst, fn, svc, *a, **kw):
        if svc == "customers-service":
            return {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "breaking_changes": [], "confirmed_consumer_count": 0, "confirmed_endpoint_consumers": [], "spec_status": "source_inferred", "api_evidence_metadata": {"source_type": "spring_boot_static_annotations", "controllers_examined": 1, "routes_discovered": 3, "breaking_changes_detected": 0, "unsupported_patterns": []}, "limitations": ["No OpenAPI spec"]}
        return {"api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["api-gateway"], "breaking_messages": ["removed GET /visits"], "breaking_changes": [{"method": "GET", "path": "/visits", "reason": "removed"}], "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [{"consumer": "api-gateway", "method": "GET", "path": "/visits", "source": "contract_test", "verified": True}], "spec_status": "source_inferred", "api_evidence_metadata": {"source_type": "spring_boot_static_annotations", "controllers_examined": 1, "routes_discovered": 2, "breaking_changes_detected": 1, "unsupported_patterns": []}, "limitations": ["No OpenAPI spec"]}

    ev_template = {
        "schema_version": "1.0", "external_repo": "tharangajw/spring-petclinic-microservices", "pr_number": 30,
        "expected_sha": "a" * 40, "actual_sha": "a" * 40, "sha_verified": True, "workflow_run_id": 123,
        "build_status": "succeeded", "runtime_status": "running",
        "telemetry": {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "svc"}}]}, "scopeSpans": [{"spans": [{"traceId": "t1", "spanId": "s1", "parentSpanId": "", "name": "GET /ok", "kind": "SPAN_KIND_SERVER", "startTimeUnixNano": 1000, "endTimeUnixNano": 5000, "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}]}]}]}], "spans": [], "http_probes": {"tested": 2, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": 0.0, "scope": "probe_derived"}, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0},
        "kubernetes_available": True, "pod_restarts": 0,
        "field_completeness": {"otel_spans": True, "cpu_spike_pct": True, "mem_spike_pct": True, "error_rate_pct": True, "pod_restarts": True},
        "missing_evidence_reasons": [], "timestamps": {"started_at": "2026-12-27T00:00:00+00:00", "completed_at": "2026-12-27T00:01:00+00:00"},
    }
    checks = []
    with patch("app.phases.phase2.TRUSTED_ENDPOINT_CONSUMER_SOURCES", frozenset({"contract_test"})), \
         patch("app.phases.runner_phase3.get_phase1_features", return_value={"commit_freq": 5.0, "co_deploy_rate": 0.2, "coupling_index": 0.2}), \
         patch("app.phases.runner_phase3.get_phase2_features", side_effect=_p2_for), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)), \
         patch("app.phases.runner_phase3.post_pr_comment"), \
         patch("app.phases.runner_phase3.update_check_progress"):
        backend_rp3.complete_runner_phase3_job("j-p2-a", {**ev_template, "job_id": "j-p2-a", "service_name": "customers-service"})
        backend_rp3.complete_runner_phase3_job("j-p2-b", {**ev_template, "job_id": "j-p2-b", "service_name": "visits-service"})

    assert checks[0][3] == "failure"
    rj_a = json.loads(db.get_runner_job("j-p2-a")["result_json"])
    rj_b = json.loads(db.get_runner_job("j-p2-b")["result_json"])
    assert rj_a["decision"] == "INCOMPLETE" and rj_a["p2"]["api_changes"] == 0
    assert rj_b["decision"] == "HIGH_RISK" and rj_b["p2"]["api_changes"] == 1


def test_fix1_source_derived_never_enters_ml_scorer(monkeypatch, tmp_path):
    """Fix 1: OpenAPI verified reaches predict_cscore; source_inferred/partial NEVER call predict_cscore."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "fix1.db"))
    db.init_db()
    repo = db.add_repo("org/fix1", installation_id=1)

    scorer_calls = []
    from app.ml import scorer as real_scorer

    def spy_scorer(feats):
        scorer_calls.append(feats)
        return real_scorer.predict_cscore(feats)

    monkeypatch.setattr(pipeline, "predict_cscore", spy_scorer)
    monkeypatch.setattr(pipeline, "discover_services", lambda *a, **kw: {"confirmed_services": ["svc"], "discovery_status": "complete", "limitations": []})
    monkeypatch.setattr(pipeline, "get_pr_services", lambda *a, **kw: ["svc"])
    monkeypatch.setattr(pipeline, "collect_repo_history", lambda *a, **kw: {})
    monkeypatch.setattr(pipeline, "get_phase1_features", lambda *a, **kw: {"commit_freq": 5.0, "co_deploy_rate": 0.2, "coupling_index": 0.2})
    monkeypatch.setattr(pipeline, "run_ephemeral_pr_sandbox", lambda **kw: {
        "sandbox_id": "sbx", "status": "ok", "evidence_source": "instrumented_runtime", "evidence_complete": True,
        "features": {"max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0},
        "normalized_spans": [], "prometheus_metrics": {}, "error_rate_source": "probe_derived", "error_rate_complete": True,
    })
    monkeypatch.setattr(pipeline, "_safe_create_check", lambda *a, **kw: (101, None))
    checks = []
    monkeypatch.setattr(pipeline, "_safe_complete_check", lambda *a, **kw: (checks.append(a) or (True, None)))

    # 1. OpenAPI verified -> calls predict_cscore
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "spec_status": "no_breaking_changes", "spec_deleted": False,
    })
    pipeline.run_pipeline(repo, 1, "a" * 40, "main", base_sha="b" * 40)
    assert len(scorer_calls) == 1
    assert checks[-1][3] == "success"

    # 2. source_inferred (0 changes) -> NEVER calls predict_cscore, INCOMPLETE -> neutral
    scorer_calls.clear()
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "downstream_services": [], "breaking_messages": [], "spec_status": "source_inferred", "spec_deleted": False,
    })
    pipeline.run_pipeline(repo, 2, "a" * 40, "main", base_sha="b" * 40)
    assert scorer_calls == []
    assert checks[-1][3] == "neutral"

    # 3. source_inferred (+ changes, generic downstream only, NO endpoint consumer) -> INCOMPLETE -> neutral
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["gw"],
        "breaking_messages": ["removed GET /visits"],
        "breaking_changes": [{"method": "GET", "path": "/visits", "reason": "removed"}],
        "confirmed_consumer_count": 0, "confirmed_endpoint_consumers": [],
        "spec_status": "source_inferred", "spec_deleted": False,
        "dependency_evidence": {"discovery_status": "complete"},
    })
    pipeline.run_pipeline(repo, 3, "a" * 40, "main", base_sha="b" * 40)
    assert scorer_calls == []
    assert checks[-1][3] == "neutral"

    # 3b. source_inferred (+ changes, exact allowlisted endpoint consumer) -> deterministic guardrail -> failure
    monkeypatch.setattr(phase2, "TRUSTED_ENDPOINT_CONSUMER_SOURCES", frozenset({"contract_test"}))
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["gw"],
        "breaking_messages": ["removed GET /visits"],
        "breaking_changes": [{"method": "GET", "path": "/visits", "reason": "removed"}],
        "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [{"consumer": "gw", "method": "GET", "path": "/visits", "source": "contract_test", "verified": True}],
        "spec_status": "source_inferred", "spec_deleted": False,
        "dependency_evidence": {"discovery_status": "complete"},
    })
    pipeline.run_pipeline(repo, 31, "a" * 40, "main", base_sha="b" * 40)
    assert scorer_calls == []
    assert checks[-1][3] == "failure"
    assert "Source Contract Break Guardrail" in checks[-1][4]
    assert "phase2_source_contract_break_guardrail" in checks[-1][5]
    assert "N/A (Not Scored)" in checks[-1][5]

    # 4. source_inferred_partial (even with confirmed endpoint consumer) -> NEVER calls predict_cscore, stays INCOMPLETE -> neutral
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["gw"],
        "breaking_messages": ["removed GET /visits"],
        "breaking_changes": [{"method": "GET", "path": "/visits", "reason": "removed"}],
        "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [{"consumer": "gw", "method": "GET", "path": "/visits", "source": "contract_test", "verified": True}],
        "spec_status": "source_inferred_partial", "spec_deleted": False,
        "dependency_evidence": {"discovery_status": "complete"},
    })
    pipeline.run_pipeline(repo, 4, "a" * 40, "main", base_sha="b" * 40)
    assert scorer_calls == []
    assert checks[-1][3] == "neutral"

    # 5. source_inferred (+ changes, discovery_status != complete) -> uncertain consumers -> INCOMPLETE -> neutral
    monkeypatch.setattr(pipeline, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 1, "downstream_count": 1, "blast_radius": 1, "downstream_services": ["gw"],
        "breaking_messages": ["removed GET /visits"],
        "breaking_changes": [{"method": "GET", "path": "/visits", "reason": "removed"}],
        "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [{"consumer": "gw", "method": "GET", "path": "/visits", "source": "contract_test", "verified": True}],
        "spec_status": "source_inferred", "spec_deleted": False,
        "dependency_evidence": {"discovery_status": "discovery_error"},
    })
    pipeline.run_pipeline(repo, 5, "a" * 40, "main", base_sha="b" * 40)
    assert scorer_calls == []
    assert checks[-1][3] == "neutral"


def test_fix2_immutable_base_sha_provenance(monkeypatch, tmp_path):
    """Fix 2: Base and PR inventories use exact immutable base_sha and head_sha, never moving branch names."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "fix2.db"))
    db.init_db()
    repo_id = db.add_repo("org/sha-repo")["id"]

    tree_refs = []
    file_refs = []
    base_sha = "1" * 40
    head_sha = "2" * 40

    def fake_tree(inst, fn, svc, ref):
        tree_refs.append(ref)
        return ["svc/src/main/java/OwnerHandler.java"]

    def fake_fetch(inst, fn, path, ref):
        if path.endswith(".java"):
            file_refs.append((path, ref))
            return '@RestController public class OwnerHandler { @GetMapping("/owners") public String list() { return ""; } }'
        return None

    monkeypatch.setattr(phase2, "_list_service_controller_files", fake_tree)
    monkeypatch.setattr(phase2, "fetch_file", fake_fetch)

    res = phase2.get_phase2_features(1, "org/sha-repo", "svc", repo_id, "main", head_sha, base_sha=base_sha)
    assert tree_refs == [base_sha, head_sha]
    assert file_refs == [("svc/src/main/java/OwnerHandler.java", base_sha), ("svc/src/main/java/OwnerHandler.java", head_sha)]
    assert "main" not in tree_refs
    assert res["api_evidence_metadata"]["base_sha"] == base_sha
    assert res["api_evidence_metadata"]["head_sha"] == head_sha


def test_fix3_comments_strings_kotlin_params_and_discovery(monkeypatch):
    """Fix 3: Lexical comment removal, string literals, Kotlin params/raw strings, and non-keyword controller discovery."""
    files = {
        "svc/src/main/kotlin/OwnerHandler.kt": '''
        // @GetMapping("/commented-out-line")
        /*
         * @RequestMapping(value = "/commented-out-block", method = RequestMethod.DELETE)
         */
        @RestController
        @RequestMapping("/owners")
        class OwnerHandler {
            val fake = "@GetMapping(\\"/inside-string\\")"
            val raw = """
                @PostMapping("/inside-raw-string")
            """

            @GetMapping(
                value = ["/list//v1", "/all"]
            )
            fun listOwners(
                @PathVariable("id") ownerId: Long,
                @RequestParam(required = false) filter: String? = null,
                @RequestParam(defaultValue = "0") page: Int,
                @RequestParam sort: String
            ): List<String> = emptyList()

            @PostMapping("/create")
            fun createOwner(
                @RequestBody request: OwnerRequest
            ): String {
                return "http://example.com"
            }
        }
        '''
    }
    inv = phase2.extract_spring_boot_api_inventory(files)
    assert inv["controllers_examined"] == 1
    assert inv["unsupported_patterns"] == []
    routes = {(r["method"], r["path"]): r for r in inv["routes"]}
    assert ("GET", "/owners/commented-out-line") not in routes
    assert ("DELETE", "/owners/commented-out-block") not in routes
    assert ("GET", "/inside-string") not in routes
    assert ("POST", "/inside-raw-string") not in routes
    assert ("GET", "/owners/list/v1") in routes
    assert ("GET", "/owners/all") in routes
    assert routes[("GET", "/owners/all")]["required_params"] == ["id", "sort"]
    assert routes[("POST", "/owners/create")]["request_body_type"] == "OwnerRequest"

    # Controller discovery does NOT require 'controller' in filename, and respects scan cap -> partial
    monkeypatch.setattr(phase2, "MAX_SOURCE_FILES", 1)
    with patch("app.github.client.gh_get", return_value={"tree": [
        {"type": "blob", "path": "svc/src/main/java/AHandler.java"},
        {"type": "blob", "path": "svc/src/main/java/BHandler.java"},
        {"type": "blob", "path": "svc/src/test/java/BHandlerTest.java"},
    ]}), patch.object(phase2, "fetch_file", return_value='@RestController class A { @GetMapping("/a") String a(){return "";} }'):
        fb = phase2._run_source_api_inventory_fallback(1, "org/r", "svc", "main", "2" * 40, base_sha="1" * 40)
    assert fb["spec_status"] == "source_inferred_partial"
    assert any("scan cap" in u for u in fb["metadata"]["unsupported_patterns"])


def test_endpoint_specific_consumer_guardrail_matrix_and_runner_parity(monkeypatch, tmp_path):
    """Verify explicit allowlist, count reconciliation, deduplication, negative cases, and pipeline vs runner parity."""
    p1 = {"commit_freq": 5.0, "co_deploy_rate": 0.2, "coupling_index": 0.2}
    feats = {"commit_freq": 5.0, "co_deploy_rate": 0.2, "api_changes": 1, "downstream_count": 1, "max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0}
    base_p2 = {
        "spec_status": "source_inferred",
        "api_changes": 1,
        "downstream_count": 1,
        "downstream_services": ["gw"],
        "blast_radius": 1,
        "breaking_changes": [{"method": "DELETE", "path": "/owners/item/{id}", "reason": "removed"}],
        "dependency_evidence": {"discovery_status": "complete"},
    }

    # Production default allowlist is empty -> even 'contract_test' stays INCOMPLETE in current codebase
    assert phase2.TRUSTED_ENDPOINT_CONSUMER_SOURCES == frozenset()
    r_prod_empty = phase2.evaluate_source_contract_guardrail({
        **base_p2, "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [{"consumer": "gw", "method": "DELETE", "path": "/owners/item/{id}", "source": "contract_test", "verified": True}],
    }, p1, feats)
    assert r_prod_empty["decision"] == "INCOMPLETE"

    # With test-scoped allowlist:
    monkeypatch.setattr(phase2, "TRUSTED_ENDPOINT_CONSUMER_SOURCES", frozenset({"contract_test"}))

    # 1. Legitimate allowlisted source, 1 matching consumer, count=1 -> HIGH_RISK
    good_record = {"consumer": "gw", "method": "DELETE", "path": "/owners/item/{id}", "source": "contract_test", "verified": True}
    r_ok = phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [good_record]}, p1, feats)
    assert r_ok["decision"] == "HIGH_RISK" and r_ok["cscore"] == 98.0 and r_ok["ml_cscore"] is None
    assert r_ok["governance_overrides"] == ["phase2_source_contract_break_guardrail"]

    # 2-6. Unknown/forged/empty sources & verified=False -> INCOMPLETE
    for bad_src in ("forged", "client_hint", "heuristic", "", None):
        r_src = phase2.evaluate_source_contract_guardrail({
            **base_p2, "confirmed_consumer_count": 1,
            "confirmed_endpoint_consumers": [{**good_record, "source": bad_src}],
        }, p1, feats)
        assert r_src["decision"] == "INCOMPLETE"
    r_unver = phase2.evaluate_source_contract_guardrail({
        **base_p2, "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [{**good_record, "verified": False}],
    }, p1, feats)
    assert r_unver["decision"] == "INCOMPLETE"

    # 7-13. Missing, mismatched (too high / too low), bool, float, str, negative counts -> INCOMPLETE
    for bad_cnt in (None, 2, 0, True, False, 1.0, "1", -1):
        r_cnt = phase2.evaluate_source_contract_guardrail({
            **base_p2, "confirmed_consumer_count": bad_cnt,
            "confirmed_endpoint_consumers": [good_record],
        }, p1, feats)
        assert r_cnt["decision"] == "INCOMPLETE"

    # 14. Duplicate records deduplicate to 1: count=2 fails, count=1 succeeds
    r_dup_mismatch = phase2.evaluate_source_contract_guardrail({
        **base_p2, "confirmed_consumer_count": 2,
        "confirmed_endpoint_consumers": [good_record, {**good_record}],
    }, p1, feats)
    assert r_dup_mismatch["decision"] == "INCOMPLETE"
    r_dup_ok = phase2.evaluate_source_contract_guardrail({
        **base_p2, "confirmed_consumer_count": 1,
        "confirmed_endpoint_consumers": [good_record, {**good_record}],
    }, p1, feats)
    assert r_dup_ok["decision"] == "HIGH_RISK"

    # 15-17. Different endpoint, different HTTP method, malformed records -> INCOMPLETE
    assert phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [{**good_record, "path": "/other"}]}, p1, feats)["decision"] == "INCOMPLETE"
    assert phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [{**good_record, "method": "GET"}]}, p1, feats)["decision"] == "INCOMPLETE"
    assert phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": ["malformed"]}, p1, feats)["decision"] == "INCOMPLETE"
    assert phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [good_record, "malformed"]}, p1, feats)["decision"] == "INCOMPLETE"

    # 18-20. Generic dependency only -> INCOMPLETE; runner & pipeline parity
    assert phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 0, "confirmed_endpoint_consumers": []}, p1, feats)["decision"] == "INCOMPLETE"

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "par.db"))
    db.init_db()
    repo = db.add_repo("org/par", installation_id=1)
    db.create_runner_job(
        job_id="j-par-gen", repo_id=repo["id"], repo_full_name="org/par",
        installation_id=1, pr_number=40, head_sha="a" * 40, service_name="visits",
        check_id=501, status="dispatched",
    )
    ev = {
        "schema_version": "1.0", "job_id": "j-par-gen", "external_repo": "org/par", "pr_number": 40,
        "expected_sha": "a" * 40, "actual_sha": "a" * 40, "sha_verified": True, "workflow_run_id": 1,
        "service_name": "visits", "build_status": "succeeded", "runtime_status": "running",
        "telemetry": {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "visits"}}]}, "scopeSpans": [{"spans": [{"traceId": "t1", "spanId": "s1", "parentSpanId": "", "name": "GET /ok", "kind": "SPAN_KIND_SERVER", "startTimeUnixNano": 1000, "endTimeUnixNano": 5000, "attributes": [{"key": "http.response.status_code", "value": {"intValue": 200}}]}]}]}], "spans": [], "http_probes": {"tested": 2, "http_5xx_count": 0, "http_4xx_count": 0, "probe_error_rate_pct": 0.0, "scope": "probe_derived"}, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0},
        "kubernetes_available": True, "pod_restarts": 0,
        "field_completeness": {"otel_spans": True, "cpu_spike_pct": True, "mem_spike_pct": True, "error_rate_pct": True, "pod_restarts": True},
        "missing_evidence_reasons": [], "timestamps": {"started_at": "2026-12-27T00:00:00+00:00", "completed_at": "2026-12-27T00:01:00+00:00"},
    }
    checks = []
    with patch("app.phases.runner_phase3.get_phase1_features", return_value=p1), \
         patch("app.phases.runner_phase3.get_phase2_features", return_value={**base_p2, "confirmed_consumer_count": 0, "confirmed_endpoint_consumers": []}), \
         patch("app.phases.runner_phase3.complete_check", side_effect=lambda *a: checks.append(a)):
        out = backend_rp3.complete_runner_phase3_job("j-par-gen", ev)
    assert out["decision"] == "INCOMPLETE"
    assert checks[0][3] == "neutral"


def test_adversarial_mixed_and_conflicting_consumer_evidence(monkeypatch):
    """Verify valid records NEVER conceal forged, invalid, or conflicting records in confirmed_endpoint_consumers."""
    p1 = {"commit_freq": 5.0, "co_deploy_rate": 0.2, "coupling_index": 0.2}
    feats = {"commit_freq": 5.0, "co_deploy_rate": 0.2, "api_changes": 1, "downstream_count": 1, "max_call_depth": 1, "sync_call_count": 0, "cpu_spike_pct": 10.0, "mem_spike_pct": 20.0, "error_rate_pct": 0.0, "pod_restarts": 0}
    base_p2 = {
        "spec_status": "source_inferred",
        "api_changes": 1,
        "downstream_count": 2,
        "downstream_services": ["gw", "admin"],
        "blast_radius": 2,
        "breaking_changes": [{"method": "DELETE", "path": "/owners/item/{id}", "reason": "removed"}],
        "dependency_evidence": {"discovery_status": "complete"},
    }
    monkeypatch.setattr(phase2, "TRUSTED_ENDPOINT_CONSUMER_SOURCES", frozenset({"contract_test", "verified_otel_trace"}))
    legit = {"consumer": "gw", "method": "DELETE", "path": "/owners/item/{id}", "source": "contract_test", "verified": True}
    legit2 = {"consumer": "admin", "method": "DELETE", "path": "/owners/item/{id}", "source": "contract_test", "verified": True}

    # Adversarial 1-13: any invalid/untrusted/conflicting record before, after, or among valid records -> INCOMPLETE
    bad_entries = [
        {**legit2, "source": "forged"},                                    # 1. forged source
        {**legit, "verified": False},                                      # 2. verified=False duplicate
        {**legit2, "consumer": ""},                                        # 3. empty consumer identity
        {"consumer": "admin", "method": "DELETE", "path": "/owners/item/{id}", "verified": True},  # 4. missing source
        {**legit2, "method": "INVALID_VERB"},                              # 5. malformed HTTP method
        {**legit2, "path": ""},                                            # 6. malformed endpoint path
        {**legit2, "source": "client_hint"},                               # 7. arbitrary unknown source
        {**legit, "source": "verified_otel_trace"},                        # 8. conflicting source for same consumer/method/path
        {**legit, "verified": "true"},                                     # 9. conflicting verification metadata
    ]
    for bad in bad_entries:
        for lst in ([legit, bad], [bad, legit], [legit, legit2, bad]):
            res = phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": lst}, p1, feats)
            assert res["decision"] == "INCOMPLETE" and res["cscore"] is None and res["ml_cscore"] is None

    # 14-16: 2 distinct consumers -> count=2 HIGH_RISK; 1 matching + 1 valid unrelated endpoint -> count=1 HIGH_RISK (count=2 fails)
    res_two = phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 2, "confirmed_endpoint_consumers": [legit, legit2]}, p1, feats)
    assert res_two["decision"] == "HIGH_RISK" and res_two["cscore"] == 98.0 and res_two["ml_cscore"] is None

    unrelated_valid = {"consumer": "admin", "method": "GET", "path": "/unrelated", "source": "contract_test", "verified": True}
    res_unrel_ok = phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 1, "confirmed_endpoint_consumers": [legit, unrelated_valid]}, p1, feats)
    assert res_unrel_ok["decision"] == "HIGH_RISK"
    res_unrel_inflated = phase2.evaluate_source_contract_guardrail({**base_p2, "confirmed_consumer_count": 2, "confirmed_endpoint_consumers": [legit, unrelated_valid]}, p1, feats)
    assert res_unrel_inflated["decision"] == "INCOMPLETE"



