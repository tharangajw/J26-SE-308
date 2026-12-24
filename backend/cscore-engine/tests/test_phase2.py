import os
import subprocess
import tempfile

import pytest

from app.core import db
from app.phases import phase2

OLD_SPEC = """openapi: 3.0.3
info: {title: T, version: 1.0.0}
paths:
  /books:
    get:
      responses:
        "200": {description: OK}
  /books/{id}:
    parameters:
      - {name: id, in: path, required: true, schema: {type: string}}
    delete:
      responses:
        "200": {description: OK}
"""

NEW_SPEC = """openapi: 3.0.3
info: {title: T, version: 1.0.0}
paths:
  /books:
    get:
      responses:
        "200": {description: OK}
"""

NON_BREAKING_SPEC = """openapi: 3.0.3
info: {title: T, version: 1.0.0}
paths:
  /books:
    get:
      responses:
        "200": {description: OK}
  /books/{id}:
    parameters:
      - {name: id, in: path, required: true, schema: {type: string}}
    delete:
      responses:
        "200": {description: OK}
  /authors:
    get:
      responses:
        "200": {description: OK}
"""


def _setup_temp_db(monkeypatch, tmp_path):
    db_file = str(tmp_path / "test_phase2.db")
    monkeypatch.setattr(db, "DB_PATH", db_file)
    db.init_db()
    phase2._AUTO_DISCOVERED_EDGES.clear()


def test_oasdiff_detects_removed_endpoint_and_excludes_non_breaking():
    count, messages = phase2.count_breaking_changes(OLD_SPEC, OLD_SPEC)
    assert count == 0
    assert messages == []

    nb_res = phase2.count_breaking_changes_detailed(OLD_SPEC, NON_BREAKING_SPEC)
    assert nb_res["status"] == "no_breaking_changes"
    assert nb_res["count"] == 0

    b_res = phase2.count_breaking_changes_detailed(OLD_SPEC, NEW_SPEC)
    assert b_res["status"] == "breaking_changes_found"
    assert b_res["count"] >= 1


def test_oasdiff_invalid_spec_exit_102_execution_error_and_temp_cleanup(monkeypatch):
    # 1. Invalid YAML triggers exit code 102 -> status="invalid", count=None
    inv_res = phase2.count_breaking_changes_detailed(OLD_SPEC, "not: [valid: yaml")
    assert inv_res["status"] == "invalid"
    assert inv_res["count"] is None
    with pytest.raises(RuntimeError):
        phase2.count_breaking_changes(OLD_SPEC, "not: [valid: yaml")

    # 2. Mocked execution error -> status="comparison_error"
    monkeypatch.setattr(
        phase2.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(args=[], returncode=2, stdout="", stderr="binary crash"),
    )
    err_res = phase2.count_breaking_changes_detailed(OLD_SPEC, NEW_SPEC)
    assert err_res["status"] == "comparison_error"
    assert err_res["count"] is None

    # 3. Mocked mixed severity (level 3 breaking vs level 2 warning) & empty list
    monkeypatch.setattr(
        phase2.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout='[{"text": "removed endpoint", "level": 3}, {"text": "minor warn", "level": 2}]',
            stderr="",
        ),
    )
    sev_res = phase2.count_breaking_changes_detailed(OLD_SPEC, NEW_SPEC)
    assert sev_res["status"] == "breaking_changes_found"
    assert sev_res["count"] == 1
    assert sev_res["messages"] == ["removed endpoint"]
    assert sev_res["warnings"] == ["minor warn"]

    # 4. Verify temp directories are cleaned up
    leftover = [d for d in os.listdir(tempfile.gettempdir()) if d.startswith("cscore_oasdiff_")]
    assert leftover == []


def test_dependency_discovery_compose_urls_infra_duplicates_and_reconciliation(monkeypatch, tmp_path):
    _setup_temp_db(monkeypatch, tmp_path)
    repo1 = db.add_repo("org/repo1")["id"]
    repo2 = db.add_repo("org/repo2")["id"]

    # Pre-existing manual edge in repo1 (unknown provenance -> must be preserved)
    db.add_dependency(repo1, "manual-svc", "book")
    # Repo2 edge (must remain isolated)
    db.add_dependency(repo2, "other-consumer", "book")

    compose_v1 = """
services:
  order:
    depends_on:
      - book
      - postgres
      - redis
      - otel-collector
    environment:
      BOOK_URL: http://book:8000/api
      EXTERNAL_URL: https://external-order-portal.com/hook
      UNSUPPORTED: grpc://book:9090
  book:
    depends_on:
      - auth-db
  postgres:
    image: postgres:15
  redis:
    image: redis:7
  otel-collector:
    image: otel/opentelemetry-collector-contrib:0.98.0
  auth-db:
    image: postgres:15
"""

    for fname in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        monkeypatch.setattr(
            phase2,
            "fetch_file",
            lambda inst, fn, path, ref, target=fname: compose_v1 if path == target else None,
        )
        res = phase2.discover_dependencies_detailed(1, "org/repo1", repo1, ref="main")
        assert res["status"] == "complete"
        edge_pairs = {(e["consumer"], e["provider"]) for e in res["edges"]}
        assert edge_pairs == {("order", "book")}
        # Evidence classification: declared + potential, never confirmed/observed
        assert set(res["edges"][0]["evidence_types"]) == {"declared", "potential"}
        assert "postgres" in res["filtered_infrastructure"]
        assert "redis" in res["filtered_infrastructure"]
        assert any(ext["host"] == "external-order-portal.com" for ext in res["external_dependencies"])
        assert any("grpc://" in lim for lim in res["limitations"])

    # Repeated discovery does not inflate discovered_count
    assert res["discovered_count"] == 0

    # Reconcile when Compose removes order -> book
    compose_v2 = """
services:
  order:
    image: order:latest
  book:
    image: book:latest
"""
    monkeypatch.setattr(
        phase2,
        "fetch_file",
        lambda inst, fn, path, ref: compose_v2 if path == "docker-compose.yml" else None,
    )
    res_v2 = phase2.discover_dependencies_detailed(1, "org/repo1", repo1, ref="main")
    assert res_v2["reconciled_removed"] == 1
    remaining = {(r["consumer"], r["provider"]) for r in db.get_all_dependencies(repo1)}
    # Auto-discovered edge removed; manual edge preserved; repo2 untouched
    assert remaining == {("manual-svc", "book")}
    assert {(r["consumer"], r["provider"]) for r in db.get_all_dependencies(repo2)} == {("other-consumer", "book")}


def test_downstream_graph_direct_transitive_cycles_and_disconnected():
    edges = [
        {"consumer": "api-gateway", "provider": "order-service"},
        {"consumer": "order-service", "provider": "book-service"},
        {"consumer": "book-service", "provider": "api-gateway"},  # cycle!
        {"consumer": "dup-check", "provider": "book-service"},
        {"consumer": "dup-check", "provider": "book-service"},   # duplicate
        {"consumer": "redis", "provider": "book-service"},       # infra must be excluded
    ]
    graph = phase2.analyze_downstream_impact(edges, "book-service")
    assert graph["direct_consumers"] == ["dup-check", "order-service"]
    assert graph["transitive_consumers"] == ["api-gateway"]
    assert graph["direct_count"] == 2
    assert graph["transitive_count"] == 1
    assert graph["total_downstream_count"] == 3

    isolated = phase2.analyze_downstream_impact(edges, "standalone-service")
    assert isolated["direct_consumers"] == []
    assert isolated["transitive_consumers"] == []
    assert isolated["total_downstream_count"] == 0


def test_get_phase2_features_missing_deleted_and_breaking_without_consumers(monkeypatch, tmp_path):
    _setup_temp_db(monkeypatch, tmp_path)
    repo_id = db.add_repo("org/repo")["id"]

    # Case 1: Deleted spec in PR (present in base, missing in head)
    def fetch_deleted(inst, fn, path, ref):
        if path == "book-service/openapi.yaml" and ref == "main":
            return OLD_SPEC
        return None

    monkeypatch.setattr(phase2, "fetch_file", fetch_deleted)
    res_del = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", "sha123")
    assert res_del["spec_status"] == "missing"
    assert res_del["spec_deleted"] is True
    assert res_del["blast_radius_evidence_complete"] is False

    # Case 2: Missing base spec (new spec in head)
    monkeypatch.setattr(
        phase2,
        "fetch_file",
        lambda inst, fn, path, ref: NEW_SPEC if (path == "book-service/openapi.yml" and ref == "sha123") else None,
    )
    res_new = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", "sha123")
    assert res_new["spec_status"] == "missing"
    assert res_new["spec_deleted"] is False
    assert res_new["selected_spec_path"] == "book-service/openapi.yml"

    # Case 3: Breaking changes found with 0 consumers + discovery failure
    def fetch_breaking_no_compose(inst, fn, path, ref):
        if path == "book-service/openapi.yaml":
            return OLD_SPEC if ref == "main" else NEW_SPEC
        if path == "docker-compose.yml":
            raise RuntimeError("GitHub 503")
        return None

    monkeypatch.setattr(phase2, "fetch_file", fetch_breaking_no_compose)
    res_brk = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", "sha123")
    assert res_brk["api_changes"] >= 1
    assert res_brk["downstream_count"] == 0
    assert res_brk["breaking_without_known_consumers"] is True
    assert res_brk["dependency_evidence"]["discovery_status"] == "discovery_error"
    assert res_brk["blast_radius_evidence_complete"] is False


def test_pr_head_dependency_isolation_and_fallback(monkeypatch, tmp_path):
    _setup_temp_db(monkeypatch, tmp_path)
    repo_id = db.add_repo("org/repo")["id"]

    # Canonical base branch (main) has old-consumer -> book-service, but NOT order-service -> book-service
    base_compose = """
services:
  old-consumer:
    depends_on: [book-service]
  book-service:
    image: book:1
  order-service:
    image: order:1
  api-gateway:
    depends_on: [order-service]
"""
    # PR A (head_sha="pr_a_sha") adds order-service -> book-service and removes old-consumer -> book-service
    pr_a_compose = """
services:
  old-consumer:
    image: old:1
  book-service:
    image: book:1
  order-service:
    depends_on: [book-service]
  api-gateway:
    depends_on: [order-service]
"""
    # PR B (head_sha="pr_b_sha") is an unrelated PR that reverts/uses base compose
    pr_b_compose = base_compose

    # Seed canonical base-branch registry
    monkeypatch.setattr(
        phase2,
        "fetch_file",
        lambda inst, fn, path, ref: base_compose if path == "docker-compose.yml" and ref == "main" else None,
    )
    phase2.auto_discover_dependencies(1, "org/repo", repo_id, ref="main")
    assert {(r["consumer"], r["provider"]) for r in db.get_all_dependencies(repo_id)} == {
        ("api-gateway", "order-service"),
        ("old-consumer", "book-service"),
    }

    # Evaluate PR A: OpenAPI old at main, new at pr_a_sha; Compose at pr_a_sha
    openapi_calls = []

    def fetch_pr_a(inst, fn, path, ref):
        if path == "book-service/openapi.yaml":
            openapi_calls.append(ref)
            return OLD_SPEC if ref == "main" else NEW_SPEC
        if path == "docker-compose.yml":
            return pr_a_compose if ref == "pr_a_sha" else base_compose
        return None

    monkeypatch.setattr(phase2, "fetch_file", fetch_pr_a)
    res_a = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", "pr_a_sha")

    # 1 & 2 & 3: PR A detects order-service (direct) & api-gateway (transitive), excludes removed old-consumer
    assert res_a["direct_consumers"] == ["order-service"]
    assert res_a["transitive_consumers"] == ["api-gateway"]
    assert res_a["direct_consumer_count"] == 1
    assert res_a["transitive_consumer_count"] == 1
    assert res_a["api_changes"] >= 1
    # 7: OpenAPI revisions remain base_branch ("main") and head_sha ("pr_a_sha")
    assert openapi_calls == ["main", "pr_a_sha"]

    # 4: Shared canonical SQLite registry was NOT contaminated with order-service -> book-service
    assert {(r["consumer"], r["provider"]) for r in db.get_all_dependencies(repo_id)} == {
        ("api-gateway", "order-service"),
        ("old-consumer", "book-service"),
    }

    # 5: Subsequent unrelated PR B does NOT inherit PR A's unmerged dependency
    def fetch_pr_b(inst, fn, path, ref):
        if path == "book-service/openapi.yaml":
            return OLD_SPEC if ref == "main" else NEW_SPEC
        if path == "docker-compose.yml":
            return pr_b_compose if ref == "pr_b_sha" else base_compose
        return None

    monkeypatch.setattr(phase2, "fetch_file", fetch_pr_b)
    res_b = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", "pr_b_sha")
    assert res_b["direct_consumers"] == ["old-consumer"]
    assert "order-service" not in res_b["direct_consumers"]

    # 6: Fallback to base_branch when head_sha is unavailable (None / empty)
    def fetch_fallback(inst, fn, path, ref):
        if path == "book-service/openapi.yaml":
            return OLD_SPEC if ref == "main" else None
        if path == "docker-compose.yml":
            assert ref == "main"
            return base_compose
        return None

    monkeypatch.setattr(phase2, "fetch_file", fetch_fallback)
    res_fb = phase2.get_phase2_features(1, "org/repo", "book-service", repo_id, "main", None)
    assert res_fb["direct_consumers"] == ["old-consumer"]
