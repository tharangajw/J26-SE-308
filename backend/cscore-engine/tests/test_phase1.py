import base64
from datetime import datetime, timedelta, timezone

import pytest

from app.phases import discovery, phase1


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("utf-8")


def _commit_summary(sha: str, dt: datetime | None, raw_date: str | None = None) -> dict:
    if raw_date is not None:
        date_val = raw_date
    elif dt is not None:
        date_val = dt.astimezone(timezone.utc).isoformat()
    else:
        date_val = None
    return {
        "sha": sha,
        "commit": {
            "committer": {"date": date_val} if date_val is not None else {},
        },
    }


def test_service_of_and_root_and_generated_files():
    assert phase1.service_of("order-service/src/a.js") == "order-service"
    assert phase1.service_of("README.md") is None
    assert phase1.service_of(".github/workflows/ci.yml") is None
    assert phase1.service_of("docs/architecture.md") is None
    assert phase1.service_of("tests/test_api.py") is None
    assert phase1.service_of("order-service/package-lock.json") is None
    assert phase1.service_of("order-service/dist/bundle.min.js") is None
    assert phase1.service_of("order-service/src/a.js", confirmed_services={"book-service"}) is None
    assert phase1.service_of("book-service/src/a.js", confirmed_services={"book-service"}) == "book-service"


def test_service_discovery_with_evidence_and_exclusions(monkeypatch):
    compose_yaml = """
services:
  order-service:
    build: ./order-service
  book-service:
    build:
      context: ./book-service
  postgres:
    image: postgres:15
"""

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/contents":
            return [
                {"name": "order-service", "type": "dir"},
                {"name": "book-service", "type": "dir"},
                {"name": "payment-service", "type": "dir"},
                {"name": "misc-folder", "type": "dir"},
                {"name": "docs", "type": "dir"},
                {"name": "tests", "type": "dir"},
                {"name": ".github", "type": "dir"},
                {"name": "docker-compose.yml", "type": "file"},
                {"name": "README.md", "type": "file"},
            ]
        if path == "/repos/o/r/contents/docker-compose.yml":
            return {"content": _b64(compose_yaml)}
        if path == "/repos/o/r/contents/order-service":
            return [{"name": "Dockerfile", "type": "file"}, {"name": "package.json", "type": "file"}]
        if path == "/repos/o/r/contents/book-service":
            return [{"name": "requirements.txt", "type": "file"}]
        if path == "/repos/o/r/contents/payment-service":
            return [{"name": "go.mod", "type": "file"}]
        if path == "/repos/o/r/contents/misc-folder":
            return [{"name": "notes.txt", "type": "file"}]
        raise AssertionError(f"Unexpected path: {path}")

    monkeypatch.setattr(discovery, "gh_get", fake_gh_get)

    res = discovery.discover_services(1, "o/r")
    assert res["confirmed_services"] == ["book-service", "order-service"]
    assert res["uncertain_directories"] == ["misc-folder", "payment-service"]
    assert set(res["excluded_directories"]) == {"docs", "tests", ".github"}
    assert "docker-compose" in res["evidence"]["order-service"]
    assert "Dockerfile" in res["evidence"]["order-service"]
    assert res["discovery_status"] == "partial"


def test_phase1_single_and_multi_service_commits_and_pairwise_jaccard(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    t1 = now - timedelta(days=2)
    t2 = now - timedelta(days=5)
    t3 = now - timedelta(days=7)
    t4 = now - timedelta(days=10)
    t5 = now - timedelta(days=12)

    def fake_discovery_gh(installation_id, path, params=None):
        if path == "/repos/o/r/contents":
            return [
                {"name": "book-service", "type": "dir"},
                {"name": "order-service", "type": "dir"},
                {"name": "user-service", "type": "dir"},
            ]
        if path.startswith("/repos/o/r/contents/"):
            return [{"name": "Dockerfile", "type": "file"}, {"name": "package.json", "type": "file"}]
        raise AssertionError(path)

    def fake_phase1_gh(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            if (params or {}).get("page", 1) > 1:
                return []
            return [
                _commit_summary("c1", t1),  # book + order
                _commit_summary("c2", t2),  # book + order
                _commit_summary("c3", t3),  # book only
                _commit_summary("c4", t4),  # order only
                _commit_summary("c5", t5),  # README only (root)
            ]
        if path == "/repos/o/r/commits/c1":
            return {"files": [{"filename": "book-service/a.py"}, {"filename": "order-service/b.py"}]}
        if path == "/repos/o/r/commits/c2":
            return {"files": [{"filename": "book-service/a.py"}, {"filename": "order-service/c.py"}]}
        if path == "/repos/o/r/commits/c3":
            return {"files": [{"filename": "book-service/d.py"}]}
        if path == "/repos/o/r/commits/c4":
            return {"files": [{"filename": "order-service/e.py"}]}
        if path == "/repos/o/r/commits/c5":
            return {"files": [{"filename": "README.md"}]}
        raise AssertionError(path)

    monkeypatch.setattr(discovery, "gh_get", fake_discovery_gh)
    monkeypatch.setattr(phase1, "gh_get", fake_phase1_gh)

    res = phase1.get_phase1_features(1, "o/r", "book-service", now=now)
    # book-service: c1, c2, c3 -> 3 commits; co-deploys: c1, c2 -> 2/3
    assert res["commit_freq"] == 3
    assert res["co_deploy_rate"] == round(2 / 3, 4)
    assert res["evidence"]["root_only_commits"] == 1
    assert res["evidence"]["history_status"] == "complete"
    assert res["evidence"]["history_complete"] is True

    # Pairwise book-service vs order-service: N(A)=3, N(B)=3, N(A∩B)=2, N(A∪B)=4 -> J=0.5
    pair_bo = next(
        p for p in res["all_pairwise_co_change"]
        if p["service_a"] == "book-service" and p["service_b"] == "order-service"
    )
    assert pair_bo["commits_a"] == 3
    assert pair_bo["commits_b"] == 3
    assert pair_bo["co_change_commits"] == 2
    assert pair_bo["union_commits"] == 4
    assert pair_bo["jaccard_similarity"] == 0.5
    assert pair_bo["status"] == "computed"

    # Pairwise order-service vs user-service: N(order)=3, N(user)=0, union=3, inter=0 -> J=0.0
    pair_ou = next(
        p for p in res["all_pairwise_co_change"]
        if p["service_a"] == "order-service" and p["service_b"] == "user-service"
    )
    assert pair_ou["jaccard_similarity"] == 0.0


def test_jaccard_zero_union_edge_case():
    pairs = phase1.compute_pairwise_co_change(["svc-a", "svc-b"], {"svc-a": set(), "svc-b": set()})
    assert len(pairs) == 1
    assert pairs[0]["union_commits"] == 0
    assert pairs[0]["jaccard_similarity"] is None
    assert pairs[0]["status"] == "insufficient_evidence"


def test_duplicate_commits_and_invalid_timestamps(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    valid_t = now - timedelta(days=1)
    old_t = now - timedelta(days=45)

    monkeypatch.setattr(
        discovery,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {"order-service": ["Dockerfile"]},
            "discovery_status": "complete",
            "limitations": [],
        },
    )
    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {"order-service": ["Dockerfile"]},
            "discovery_status": "complete",
            "limitations": [],
        },
    )

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            return [
                _commit_summary("dup1", valid_t),
                _commit_summary("dup1", valid_t),          # duplicate
                _commit_summary("bad_ts", None, "not-a-date"),
                _commit_summary("missing_ts", None),
                _commit_summary("out_of_window", old_t),
            ]
        if path == "/repos/o/r/commits/dup1":
            return {"files": [{"filename": "order-service/app.py"}]}
        raise AssertionError(f"Should not fetch detail for invalid/duplicate/out-of-window commit: {path}")

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    res = phase1.get_phase1_features(1, "o/r", "order-service", now=now)
    assert res["commit_freq"] == 1
    assert res["evidence"]["commits_examined"] == 5
    assert res["evidence"]["commits_processed"] == 1
    assert res["evidence"]["duplicate_commits_removed"] == 1
    assert res["evidence"]["invalid_timestamp_commits"] == 2


def test_pagination_and_incomplete_history(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    t1 = now - timedelta(days=1)

    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {"order-service": ["Dockerfile"]},
            "discovery_status": "complete",
            "limitations": [],
        },
    )
    monkeypatch.setattr(phase1, "PER_PAGE", 2)

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            page = (params or {}).get("page", 1)
            if page == 1:
                return [_commit_summary("s1", t1), _commit_summary("s2", t1)]
            if page == 2:
                return [_commit_summary("s3", t1), _commit_summary("s4", t1)]
            return []
        return {"files": [{"filename": "order-service/main.py"}]}

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    # With max_pages=2 and PER_PAGE=2, page 2 is full -> history_complete=False (incomplete)
    res = phase1.get_phase1_features(1, "o/r", "order-service", now=now, max_pages=2)
    assert res["commit_freq"] == 4
    assert res["evidence"]["history_complete"] is False
    assert res["evidence"]["history_status"] == "incomplete"
    assert any("truncated" in msg.lower() for msg in res["evidence"]["limitations"])


def test_github_api_failure_vs_empty_repository(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {"order-service": ["Dockerfile"]},
            "discovery_status": "complete",
            "limitations": [],
        },
    )

    # Case 1: API failure
    def fail_gh_get(installation_id, path, params=None):
        raise RuntimeError("503 Service Unavailable")

    monkeypatch.setattr(phase1, "gh_get", fail_gh_get)
    res_err = phase1.get_phase1_features(1, "o/r", "order-service", now=now)
    assert res_err["evidence"]["history_status"] == "unavailable"
    assert res_err["evidence"]["history_complete"] is False
    assert len(res_err["evidence"]["errors"]) == 1

    # Case 2: Genuinely empty repository
    monkeypatch.setattr(phase1, "gh_get", lambda *a, **kw: [])
    res_empty = phase1.get_phase1_features(1, "o/r", "order-service", now=now)
    assert res_empty["evidence"]["history_status"] == "empty"
    assert res_empty["evidence"]["commits_processed"] == 0
    assert res_empty["evidence"]["errors"] == []


def test_independent_services_three_way_cochange_and_window_boundaries(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    window_start = now - timedelta(days=30)
    future_t = now + timedelta(minutes=5)

    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["svc-a", "svc-b", "svc-c", "svc-d"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {},
            "discovery_status": "complete",
            "limitations": [],
        },
    )

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            return [
                _commit_summary("tri", window_start),  # exact start boundary: touches a, b, c
                _commit_summary("solo_a", now),        # exact end boundary: touches a only
                _commit_summary("solo_d", now - timedelta(days=1)),  # touches d only (independent)
                _commit_summary("future", future_t),   # future timestamp: must be excluded
            ]
        if path == "/repos/o/r/commits/tri":
            return {
                "files": [
                    {"filename": "svc-a/1.py"},
                    {"filename": "svc-b/2.py"},
                    {"filename": "svc-c/3.py"},
                ]
            }
        if path == "/repos/o/r/commits/solo_a":
            return {"files": [{"filename": "./svc-a/4.py"}]}
        if path == "/repos/o/r/commits/solo_d":
            return {"files": [{"filename": "svc-d/5.py"}]}
        raise AssertionError(f"Unexpected call for {path}")

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    res = phase1.get_phase1_features(1, "o/r", "svc-a", now=now)
    assert res["evidence"]["commits_processed"] == 3
    assert res["commit_freq"] == 2
    assert res["co_deploy_rate"] == 0.5  # tri out of {tri, solo_a}

    pairs = {(p["service_a"], p["service_b"]): p for p in res["all_pairwise_co_change"]}
    # svc-a (2) & svc-b (1): inter=1, union=2 -> 0.5
    assert pairs[("svc-a", "svc-b")]["jaccard_similarity"] == 0.5
    # svc-b (1) & svc-c (1): inter=1, union=1 -> 1.0
    assert pairs[("svc-b", "svc-c")]["jaccard_similarity"] == 1.0
    # svc-a (2) & svc-d (1): independent -> inter=0, union=3 -> 0.0
    assert pairs[("svc-a", "svc-d")]["jaccard_similarity"] == 0.0
    assert pairs[("svc-a", "svc-d")]["status"] == "computed"


def test_partial_commit_detail_failure_retains_partial_results(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    t1 = now - timedelta(days=1)

    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {},
            "discovery_status": "complete",
            "limitations": [],
        },
    )

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            return [_commit_summary("ok1", t1), _commit_summary("fail2", t1)]
        if path == "/repos/o/r/commits/ok1":
            return {"files": [{"filename": "order-service/app.py"}]}
        if path == "/repos/o/r/commits/fail2":
            raise RuntimeError("403 rate limit exceeded")
        raise AssertionError(path)

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    res = phase1.get_phase1_features(1, "o/r", "order-service", now=now)
    assert res["commit_freq"] == 1
    assert res["evidence"]["commits_processed"] == 1
    assert res["evidence"]["history_complete"] is False
    assert res["evidence"]["history_status"] == "incomplete"
    assert len(res["evidence"]["errors"]) == 1


def test_discovery_rejects_shared_lib_generic_dockerfile_stale_registry_and_nested_compose(monkeypatch):
    compose_yaml = """
services:
  nested-order:
    build: ./services/order-service
  order-service:
    build: ./order-service
"""

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/contents":
            return [
                {"name": "order-service", "type": "dir"},
                {"name": "shared-lib", "type": "dir"},
                {"name": "generic-pkg", "type": "dir"},
                {"name": "dockerfile-only", "type": "dir"},
                {"name": "services", "type": "dir"},
                {"name": "docker-compose.yml", "type": "file"},
            ]
        if path == "/repos/o/r/contents/docker-compose.yml":
            return {"content": _b64(compose_yaml)}
        if path == "/repos/o/r/contents/order-service":
            return [{"name": "Dockerfile", "type": "file"}, {"name": "package.json", "type": "file"}]
        if path == "/repos/o/r/contents/generic-pkg":
            return [{"name": "package.json", "type": "file"}]
        if path == "/repos/o/r/contents/dockerfile-only":
            return [{"name": "Dockerfile", "type": "file"}]
        if path == "/repos/o/r/contents/services":
            return []
        raise AssertionError(f"Unexpected path: {path}")

    monkeypatch.setattr(discovery, "gh_get", fake_gh_get)
    monkeypatch.setattr(
        discovery.db,
        "get_all_dependencies",
        lambda repo_id: [{"consumer": "deleted-service", "provider": "order-service"}],
    )

    res = discovery.discover_services(1, "o/r", repo_id=42)
    # Only order-service is confirmed; shared-lib is excluded; generic-pkg, dockerfile-only, services are uncertain
    assert res["confirmed_services"] == ["order-service"]
    assert "shared-lib" in res["excluded_directories"]
    assert set(res["uncertain_directories"]) == {"dockerfile-only", "generic-pkg", "services"}
    assert res["stale_registry_services"] == ["deleted-service"]
    assert "deleted-service" not in res["confirmed_services"]
    assert "order-service" in res["registry_evidence"]
    assert any("nested build path" in lim for lim in res["limitations"])


def test_github_link_header_pagination(monkeypatch):
    from app.github import client

    class FakeResponse:
        def __init__(self, data, link=""):
            self._data = data
            self.headers = {"Link": link} if link else {}

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    monkeypatch.setattr(client, "get_installation_token", lambda inst_id: "tok")

    # 1. Link header with rel="next" -> follows actual URL and finishes when no next link
    calls = []

    def fake_get_with_next(url, headers=None, params=None, timeout=30):
        calls.append(url)
        if url == "https://api.github.com/repos/o/r/commits":
            return FakeResponse(
                [{"sha": "1"}],
                link='<https://api.github.com/repos/o/r/commits?page=2>; rel="next", <https://api.github.com/repos/o/r/commits?page=2>; rel="last"',
            )
        if url == "https://api.github.com/repos/o/r/commits?page=2":
            return FakeResponse([{"sha": "2"}], link="")
        raise AssertionError(url)

    monkeypatch.setattr(client.requests, "get", fake_get_with_next)
    items, complete, pages = client.gh_get_paginated(1, "/repos/o/r/commits", max_pages=5)
    assert [i["sha"] for i in items] == ["1", "2"]
    assert complete is True
    assert pages == 2
    assert calls == [
        "https://api.github.com/repos/o/r/commits",
        "https://api.github.com/repos/o/r/commits?page=2",
    ]

    # 2. Link header without rel="next"
    monkeypatch.setattr(
        client.requests,
        "get",
        lambda url, **kw: FakeResponse([{"sha": "only"}], link='<https://api.github.com/p=1>; rel="last"'),
    )
    items2, complete2, pages2 = client.gh_get_paginated(1, "/repos/o/r/commits", max_pages=5)
    assert [i["sha"] for i in items2] == ["only"]
    assert complete2 is True
    assert pages2 == 1

    # 3. Max page limit reached while rel="next" still exists -> is_complete=False
    monkeypatch.setattr(
        client.requests,
        "get",
        lambda url, **kw: FakeResponse(
            [{"sha": "x"}],
            link='<https://api.github.com/repos/o/r/commits?page=99>; rel="next"',
        ),
    )
    items3, complete3, pages3 = client.gh_get_paginated(1, "/repos/o/r/commits", max_pages=2)
    assert len(items3) == 2
    assert complete3 is False
    assert pages3 == 2


def test_all_invalid_timestamps_reports_invalid_evidence(monkeypatch):
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {
            "confirmed_services": ["order-service"],
            "uncertain_directories": [],
            "excluded_directories": [],
            "evidence": {},
            "discovery_status": "complete",
            "limitations": [],
        },
    )

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/o/r/commits":
            return [
                _commit_summary("bad1", None, "invalid-date"),
                _commit_summary("bad2", None),
            ]
        raise AssertionError(path)

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)

    res = phase1.get_phase1_features(1, "o/r", "order-service", now=now)
    assert res["evidence"]["history_status"] == "invalid_evidence"
    assert res["evidence"]["history_complete"] is False
    assert res["evidence"]["invalid_timestamp_commits"] == 2
    assert res["evidence"]["commits_processed"] == 0


def test_compose_image_based_discovery_petclinic_and_get_pr_services(monkeypatch):
    compose_yaml = """
services:
  visits-service:
    image: springcommunity/spring-petclinic-visits-service
  customers-service:
    image: springcommunity/spring-petclinic-customers-service:latest
  vets-service:
    image: ghcr.io:5000/springcommunity/spring-petclinic-vets-service:1.2.3@sha256:abcdef123456
  unrelated-image:
    image: busybox:latest
"""

    def fake_gh_get(installation_id, path, params=None):
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents":
            return [
                {"name": "spring-petclinic-visits-service", "type": "dir"},
                {"name": "spring-petclinic-customers-service", "type": "dir"},
                {"name": "spring-petclinic-vets-service", "type": "dir"},
                {"name": "generic-pkg", "type": "dir"},
                {"name": "shared-lib", "type": "dir"},
                {"name": "docker-compose.yml", "type": "file"},
            ]
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents/docker-compose.yml":
            return {"content": _b64(compose_yaml)}
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents/spring-petclinic-visits-service":
            return [{"name": "pom.xml", "type": "file"}, {"name": "src", "type": "dir"}]
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents/spring-petclinic-customers-service":
            return [{"name": "pom.xml", "type": "file"}, {"name": "src", "type": "dir"}]
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents/spring-petclinic-vets-service":
            return [{"name": "pom.xml", "type": "file"}, {"name": "src", "type": "dir"}]
        if path == "/repos/tharangajw/spring-petclinic-microservices/contents/generic-pkg":
            return [{"name": "package.json", "type": "file"}]
        raise AssertionError(f"Unexpected path: {path}")

    monkeypatch.setattr(discovery, "gh_get", fake_gh_get)

    res = discovery.discover_services(1, "tharangajw/spring-petclinic-microservices")
    assert res["confirmed_services"] == [
        "spring-petclinic-customers-service",
        "spring-petclinic-vets-service",
        "spring-petclinic-visits-service",
    ]
    assert "docker-compose:image" in res["evidence"]["spring-petclinic-visits-service"]
    assert "docker-compose:image" in res["evidence"]["spring-petclinic-customers-service"]
    assert "docker-compose:image" in res["evidence"]["spring-petclinic-vets-service"]
    assert "busybox" not in res["confirmed_services"]
    assert res["uncertain_directories"] == ["generic-pkg"]
    assert "shared-lib" in res["excluded_directories"]

    # Verify get_pr_services returns spring-petclinic-visits-service for Visit.java PR
    monkeypatch.setattr(
        phase1,
        "gh_get",
        lambda inst, path, params=None: [
            {"filename": "spring-petclinic-visits-service/src/main/java/org/springframework/samples/petclinic/visits/model/Visit.java"}
        ] if path == "/repos/tharangajw/spring-petclinic-microservices/pulls/10/files" else [],
    )
    pr_services = phase1.get_pr_services(1, "tharangajw/spring-petclinic-microservices", 10, discovery=res)
    assert pr_services == ["spring-petclinic-visits-service"]


def test_phase1_history_eligibility_and_ml_isolation(monkeypatch):
    """Empty, unavailable, and invalid Phase 1 history must return INCOMPLETE (neutral) without calling ML models."""
    from app.github.checks import classify_check_outcome
    from app.services import pipeline

    # 1. Shorter/sparse valid history (2 commits over 3 days) preserves observed span and remains eligible
    now = datetime(2026, 4, 15, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        phase1,
        "discover_services",
        lambda *a, **kw: {"confirmed_services": ["order-service"], "discovery_status": "confirmed", "uncertain_directories": [], "limitations": []},
    )

    def sparse_gh_get(inst, path, params=None):
        if path.endswith("/commits"):
            return [
                {"sha": "s1", "commit": {"committer": {"date": "2026-04-12T12:00:00Z"}}},
                {"sha": "s2", "commit": {"committer": {"date": "2026-04-15T12:00:00Z"}}},
            ]
        return {"files": [{"filename": "order-service/app.py"}]}

    monkeypatch.setattr(phase1, "gh_get", sparse_gh_get)
    p1_sparse = phase1.get_phase1_features(1, "org/repo", "order-service", now=now)
    assert p1_sparse["evidence"]["history_status"] == "complete"
    assert p1_sparse["evidence"]["history_eligible"] is True
    assert p1_sparse["evidence"]["sparse_history"] is True
    assert p1_sparse["evidence"]["observed_span_days"] == 3.0

    # 2. Empty, unavailable, and invalid_evidence history must NOT invoke production or candidate ML
    ml_calls = []
    monkeypatch.setattr(pipeline, "predict_cscore", lambda f: ml_calls.append(f) or {"cscore": 10.0, "decision": "LOW_RISK"})

    p2_ok = {"api_changes": 0, "downstream_count": 0, "blast_radius": 0, "spec_status": "no_breaking_changes", "spec_deleted": False}
    feats = {"commit_freq": 0, "co_deploy_rate": 0.0, "api_changes": 0, "downstream_count": 0, "max_call_depth": 1, "sync_call_count": 0, "error_rate_pct": 0.0, "pod_restarts": 0}

    for bad_status in ("empty", "unavailable", "invalid_evidence"):
        p1_bad = {
            "commit_freq": 0,
            "co_deploy_rate": 0.0,
            "coupling_index": 0.0,
            "evidence": {
                "history_status": bad_status,
                "history_eligible": False,
                "commits_processed": 0,
                "limitations": [f"History {bad_status}"],
            },
        }
        res = pipeline.evaluate_service_risk(p1_bad, p2_ok, feats, evidence_complete=True)
        assert res["decision"] == "INCOMPLETE"
        assert res["cscore"] is None
        assert res["ml_cscore"] is None
        assert "shadow_predictions" not in res
        assert "incomplete_phase1_history_evidence" in res["governance_overrides"]
        assert res["phase1_history_status"] == bad_status
        conc, _ = classify_check_outcome(res)
        assert conc == "neutral"

    assert ml_calls == []

    # 3. Valid eligible history DOES invoke ML scorer
    res_ok = pipeline.evaluate_service_risk(p1_sparse, p2_ok, feats, evidence_complete=True)
    assert res_ok["decision"] == "LOW_RISK"
    assert len(ml_calls) == 1

    # 4. Partial collection failures (pagination truncation, commit-detail failure, 300-file cap) -> history_eligible=False & ML blocked
    ml_calls.clear()

    # 4a. Pagination truncation (max_pages=1, 100 commits returned -> incomplete)
    def truncated_gh_get(inst, path, params=None):
        if path.endswith("/commits"):
            return [{"sha": f"p{i}", "commit": {"committer": {"date": "2026-04-14T12:00:00Z"}}} for i in range(phase1.PER_PAGE)]
        return {"files": [{"filename": "order-service/app.py"}]}

    monkeypatch.setattr(phase1, "gh_get", truncated_gh_get)
    p1_trunc = phase1.get_phase1_features(1, "org/repo", "order-service", now=now, max_pages=1)
    assert p1_trunc["evidence"]["history_status"] == "incomplete"
    assert p1_trunc["evidence"]["history_eligible"] is False
    res_trunc = pipeline.evaluate_service_risk(p1_trunc, p2_ok, feats, evidence_complete=True)
    assert res_trunc["decision"] == "INCOMPLETE"
    assert classify_check_outcome(res_trunc)[0] == "neutral"

    # 4b. Individual commit-detail fetch failure
    def detail_fail_gh_get(inst, path, params=None):
        if path.endswith("/commits"):
            return [
                {"sha": "ok1", "commit": {"committer": {"date": "2026-04-14T12:00:00Z"}}},
                {"sha": "bad1", "commit": {"committer": {"date": "2026-04-14T13:00:00Z"}}},
            ]
        if path.endswith("/commits/bad1"):
            raise RuntimeError("502 Bad Gateway")
        return {"files": [{"filename": "order-service/app.py"}]}

    monkeypatch.setattr(phase1, "gh_get", detail_fail_gh_get)
    p1_detail_fail = phase1.get_phase1_features(1, "org/repo", "order-service", now=now)
    assert p1_detail_fail["evidence"]["history_status"] == "incomplete"
    assert p1_detail_fail["evidence"]["history_eligible"] is False
    res_df = pipeline.evaluate_service_risk(p1_detail_fail, p2_ok, feats, evidence_complete=True)
    assert res_df["decision"] == "INCOMPLETE"
    assert classify_check_outcome(res_df)[0] == "neutral"

    # 4c. 300-file cap on a commit
    def file_cap_gh_get(inst, path, params=None):
        if path.endswith("/commits"):
            return [{"sha": "big1", "commit": {"committer": {"date": "2026-04-14T12:00:00Z"}}}]
        return {"files": [{"filename": f"order-service/f{i}.py"} for i in range(300)]}

    monkeypatch.setattr(phase1, "gh_get", file_cap_gh_get)
    p1_cap = phase1.get_phase1_features(1, "org/repo", "order-service", now=now)
    assert p1_cap["evidence"]["history_status"] == "incomplete"
    assert p1_cap["evidence"]["history_eligible"] is False
    res_cap = pipeline.evaluate_service_risk(p1_cap, p2_ok, feats, evidence_complete=True)
    assert res_cap["decision"] == "INCOMPLETE"
    assert classify_check_outcome(res_cap)[0] == "neutral"

    assert ml_calls == []
