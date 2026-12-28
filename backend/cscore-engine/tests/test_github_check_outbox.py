"""Phase 4 tests: Recoverable GitHub Check finalization outbox."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
import sys
import time
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core import db
from app.github import client as gh_client
from app.phases import runner_phase3


@pytest.fixture
def isolated_db(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "outbox_test.db"))
    db.init_db()
    return db


def _seed_job(job_id: str = "job-ob-1", *, check_id: int = 9001, batch_id: str | None = "batch-ob-1") -> dict:
    repo = db.add_repo("owner/repo", installation_id=42)
    db.create_runner_job(
        job_id=job_id,
        repo_id=repo["id"],
        repo_full_name="owner/repo",
        installation_id=42,
        pr_number=7,
        head_sha="a" * 40,
        base_branch="main",
        service_name="orders",
        check_id=check_id,
        central_repo="org/cscore",
        workflow_file="cscore-runner-phase3.yml",
        batch_id=batch_id,
        status="dispatched",
    )
    return db.get_runner_job(job_id)


def _make_ev(job_id: str = "job-ob-1", *, complete: bool = True) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    spans = []
    if complete:
        spans = [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders"}}]},
            "scopeSpans": [{"spans": [{
                "traceId": "t1", "spanId": "s1", "parentSpanId": "",
                "name": "GET /orders", "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": 1000000, "endTimeUnixNano": 2000000,
                "attributes": [{"key": "http.status_code", "value": {"intValue": 200}}],
            }]}],
        }]
    return {
        "schema_version": "1.0",
        "job_id": job_id,
        "workflow_run_id": 111,
        "external_repo": "owner/repo",
        "pr_number": 7,
        "expected_sha": "a" * 40,
        "actual_sha": "a" * 40,
        "sha_verified": True,
        "service_name": "orders",
        "build_status": "built",
        "runtime_status": "running",
        "kubernetes_available": complete,
        "pod_restarts": 0 if complete else None,
        "missing_evidence_reasons": [] if complete else ["otel_spans"],
        "timestamps": {"started_at": now, "completed_at": now},
        "telemetry": {
            "resourceSpans": spans,
            "http_probes": {"tested": 2 if complete else 0, "http_5xx_count": 0, "http_4xx_count": 0, "scope": "probe_derived"},
        },
        "field_completeness": {"otel_spans": complete, "error_rate_pct": complete, "pod_restarts": complete},
    }


def _patch_p1_p2(monkeypatch, *, decision_complete: bool = True):
    monkeypatch.setattr(runner_phase3, "get_phase1_features", lambda *a, **kw: {
        "commit_freq": 1.0, "co_deploy_rate": 0.0, "coupling_index": 0.0, "ml_coupling_index": 0.0,
        "evidence": {"history_status": "complete", "history_complete": True},
    })
    monkeypatch.setattr(runner_phase3, "get_phase2_features", lambda *a, **kw: {
        "api_changes": 0, "downstream_count": 0, "blast_radius": 0, "breaking_messages": [],
        "downstream_services": [], "spec_status": "no_breaking_changes", "blast_radius_evidence_complete": decision_complete,
    })
    monkeypatch.setattr(runner_phase3, "update_check_progress", lambda *a, **kw: None)


def test_1_and_9_succeeds_first_attempt_and_updates_existing_check_id(isolated_db, monkeypatch):
    _seed_job()
    _patch_p1_p2(monkeypatch)
    calls = []
    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: calls.append((cid, conc)))

    res = runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=True), complete_github_check=True)
    assert res["decision"] == "LOW_RISK"
    assert calls == [(9001, "success")]
    ob = db.get_github_check_finalization("batch-ob-1")
    assert ob["finalization_status"] == "synced"
    assert ob["retry_count"] == 0
    assert ob["last_synced_at"] is not None
    assert ob["check_run_id"] == 9001


def test_2_temporary_api_failure_then_retry_succeeds(isolated_db, monkeypatch):
    _seed_job()
    _patch_p1_p2(monkeypatch)
    attempts = []

    def flaky_complete(inst, fn, cid, conc, title, summary):
        attempts.append(cid)
        if len(attempts) == 1:
            resp = SimpleNamespace(status_code=503, headers={})
            raise requests.HTTPError("503 Service Unavailable", response=resp)

    monkeypatch.setattr(runner_phase3, "complete_check", flaky_complete)
    runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=True), complete_github_check=True)
    ob1 = db.get_github_check_finalization("batch-ob-1")
    assert ob1["finalization_status"] == "pending"
    assert ob1["retry_count"] == 1
    assert "HTTPError" in ob1["last_error"]

    # Fast-forward past next_retry_at
    out = runner_phase3.process_pending_github_check_finalizations(now_ts=ob1["next_retry_at"] + 1.0)
    assert out[0]["status"] == "synced"
    assert attempts == [9001, 9001]


def test_3_rate_limit_honors_retry_after_then_succeeds(isolated_db, monkeypatch):
    _seed_job()
    _patch_p1_p2(monkeypatch)
    calls = []

    def rate_limited(inst, fn, cid, conc, title, summary):
        calls.append(cid)
        if len(calls) == 1:
            resp = SimpleNamespace(status_code=429, headers={"Retry-After": "12"})
            raise requests.HTTPError("429 Too Many Requests", response=resp)

    monkeypatch.setattr(runner_phase3, "complete_check", rate_limited)
    runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=True), complete_github_check=True)
    ob = db.get_github_check_finalization("batch-ob-1")
    assert ob["finalization_status"] == "pending"
    assert ob["next_retry_at"] >= time.time() + 10.0

    # Before Retry-After, nothing is claimed
    assert runner_phase3.process_pending_github_check_finalizations(now_ts=ob["next_retry_at"] - 1.0) == []
    # After Retry-After, succeeds
    res = runner_phase3.process_pending_github_check_finalizations(now_ts=ob["next_retry_at"] + 0.5)
    assert res[0]["status"] == "synced"


def test_4_and_10_backend_restart_recovery_preserves_incomplete_failure(isolated_db, monkeypatch):
    _seed_job()
    _patch_p1_p2(monkeypatch)
    # Simulate outage during initial callback, then restart recovery
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(requests.ConnectionError("down")))
    runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=False), complete_github_check=True)
    ob = db.get_github_check_finalization("batch-ob-1")
    assert ob["finalization_status"] == "pending"
    assert ob["desired_conclusion"] == "failure"

    delivered = []
    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: delivered.append((cid, conc)))
    runner_phase3.process_pending_github_check_finalizations(now_ts=ob["next_retry_at"] + 1.0)
    assert delivered == [(9001, "failure")]
    assert db.get_github_check_finalization("batch-ob-1")["finalization_status"] == "synced"


def test_5_duplicate_callback_while_pending_drains_without_duplicate_rows(isolated_db, monkeypatch):
    _seed_job()
    _patch_p1_p2(monkeypatch)
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(requests.ConnectionError("down")))
    runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=True), complete_github_check=True)

    # Duplicate callback arrives when GitHub is back up and backoff elapsed
    ob = db.get_github_check_finalization("batch-ob-1")
    with db._db_session(commit=True) as conn:
        conn.execute("UPDATE github_check_finalization_outbox SET next_retry_at=0.0 WHERE outbox_key='batch-ob-1'")

    delivered = []
    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: delivered.append(cid))
    rep = runner_phase3.complete_runner_phase3_job("job-ob-1", _make_ev(complete=True), complete_github_check=True)
    assert rep["idempotent_replay"] is True
    assert delivered == [9001]
    assert db.get_github_check_finalization("batch-ob-1")["finalization_status"] == "synced"


def test_6_concurrent_retry_workers_claim_exclusively(isolated_db, monkeypatch):
    db.enqueue_github_check_finalization(
        outbox_key="batch-conc",
        batch_id="batch-conc",
        job_id="job-conc",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9002,
        pr_number=7,
        desired_conclusion="success",
        desired_title="Passed",
        desired_summary="ok",
    )
    calls = []

    def slow_complete(inst, fn, cid, conc, title, summary):
        time.sleep(0.05)
        calls.append(cid)

    monkeypatch.setattr(runner_phase3, "complete_check", slow_complete)
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(runner_phase3.process_pending_github_check_finalizations, 10, worker_id=f"w-{i}") for i in range(4)]
        for f in futs:
            f.result()

    assert calls == [9002]
    assert db.get_github_check_finalization("batch-conc")["finalization_status"] == "synced"


def test_7_persistent_api_failure_marks_failed_permanent(isolated_db, monkeypatch):
    db.enqueue_github_check_finalization(
        outbox_key="batch-perm",
        batch_id="batch-perm",
        job_id="job-perm",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9003,
        pr_number=7,
        desired_conclusion="failure",
        desired_title="Failed",
        desired_summary="err",
        max_retries=2,
    )
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(requests.ConnectionError("perm down")))
    runner_phase3.process_pending_github_check_finalizations(now_ts=100.0)
    ob1 = db.get_github_check_finalization("batch-perm")
    assert ob1["finalization_status"] == "pending"
    runner_phase3.process_pending_github_check_finalizations(now_ts=ob1["next_retry_at"] + 1.0)
    ob2 = db.get_github_check_finalization("batch-perm")
    assert ob2["finalization_status"] == "failed_permanent"
    assert ob2["retry_count"] == 2
    assert "ConnectionError" in ob2["last_error"]


def test_8_expired_token_401_triggers_refresh_and_succeeds(isolated_db, monkeypatch):
    db.enqueue_github_check_finalization(
        outbox_key="batch-401",
        batch_id="batch-401",
        job_id="job-401",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9004,
        pr_number=7,
        desired_conclusion="success",
        desired_title="Passed",
        desired_summary="ok",
    )
    with gh_client._TOKEN_LOCK:
        gh_client._TOKEN_CACHE[42] = ("stale-tok", time.monotonic() + 3000)

    seen_tokens = []
    monkeypatch.setattr(
        gh_client,
        "_app_jwt",
        lambda: "fake-jwt",
    )
    monkeypatch.setattr(
        gh_client.requests,
        "post",
        lambda *a, **kw: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"token": "fresh-tok"}),
    )

    def complete_with_token(inst, fn, cid, conc, title, summary):
        tok = gh_client.get_installation_token(inst)
        seen_tokens.append(tok)
        if tok == "stale-tok":
            resp = SimpleNamespace(status_code=401, headers={})
            raise requests.HTTPError("401 Bad credentials", response=resp)

    monkeypatch.setattr(runner_phase3, "complete_check", complete_with_token)
    out = runner_phase3.process_pending_github_check_finalizations()
    assert out[0]["status"] == "synced"
    assert seen_tokens == ["stale-tok", "fresh-tok"]


def test_11_and_12_crash_before_api_and_crash_after_api_before_db_sync(isolated_db, monkeypatch):
    # 11: Crash between DB persistence and GitHub API update
    db.enqueue_github_check_finalization(
        outbox_key="batch-c1",
        batch_id="batch-c1",
        job_id="job-c1",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9005,
        pr_number=7,
        desired_conclusion="failure",
        desired_title="Incomplete",
        desired_summary="missing",
    )
    delivered = []
    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: delivered.append((cid, conc)))
    runner_phase3.process_pending_github_check_finalizations()
    assert delivered == [(9005, "failure")]
    assert db.get_github_check_finalization("batch-c1")["finalization_status"] == "synced"

    # 12: Crash after GitHub API PATCH succeeds but before DB mark_synced
    db.enqueue_github_check_finalization(
        outbox_key="batch-c2",
        batch_id="batch-c2",
        job_id="job-c2",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9006,
        pr_number=7,
        desired_conclusion="success",
        desired_title="Passed",
        desired_summary="ok",
    )
    patch_calls = []

    def crash_on_sync(*a, **kw):
        raise RuntimeError("simulated crash before db sync")

    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: patch_calls.append(cid))
    orig_sync = db.mark_github_check_finalization_synced
    monkeypatch.setattr(db, "mark_github_check_finalization_synced", crash_on_sync)

    runner_phase3.process_pending_github_check_finalizations(now_ts=100.0)
    ob = db.get_github_check_finalization("batch-c2")
    assert ob["finalization_status"] == "pending"

    # Recovery runs idempotent PATCH to same check_run_id and confirms synced
    monkeypatch.setattr(db, "mark_github_check_finalization_synced", orig_sync)
    runner_phase3.process_pending_github_check_finalizations(now_ts=ob["next_retry_at"] + 1.0)
    assert patch_calls == [9006, 9006]
    assert db.get_github_check_finalization("batch-c2")["finalization_status"] == "synced"


def test_p2_120s_lease_duration(isolated_db):
    db.enqueue_github_check_finalization(
        outbox_key="batch-lease",
        batch_id="batch-lease",
        job_id="job-lease",
        repo_full_name="owner/repo",
        installation_id=42,
        check_run_id=9010,
        pr_number=7,
        desired_conclusion="success",
        desired_title="Passed",
        desired_summary="ok",
    )
    claimed = db.claim_due_github_check_finalizations("w-lease", now_ts=1000.0)
    assert len(claimed) == 1
    assert claimed[0]["lease_expires_at"] == 1120.0


def test_p2_404_and_422_immediate_permanent_failure(isolated_db, monkeypatch):
    for code in (404, 422):
        key = f"batch-perm-{code}"
        db.enqueue_github_check_finalization(
            outbox_key=key,
            batch_id=key,
            job_id=f"job-{code}",
            repo_full_name="owner/repo",
            installation_id=42,
            check_run_id=9020 + code,
            pr_number=7,
            desired_conclusion="failure",
            desired_title="Failed",
            desired_summary="err",
        )

        def fail_http(*a, _c=code):
            raise requests.HTTPError(f"{_c} Client Error", response=SimpleNamespace(status_code=_c, headers={}))

        monkeypatch.setattr(runner_phase3, "complete_check", fail_http)
        out = runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
        ob = db.get_github_check_finalization(key)
        assert out[0]["status"] == "failed_permanent"
        assert ob["finalization_status"] == "failed_permanent"
        assert ob["retry_count"] == 1


def test_p2_rate_limit_headers_numeric_http_date_x_reset_malformed_and_clamped(isolated_db, monkeypatch):
    from email.utils import formatdate

    # 1. Numeric Retry-After clamped to 300s
    db.enqueue_github_check_finalization(
        outbox_key="rl-num", batch_id="rl-num", job_id="j1", repo_full_name="owner/repo",
        installation_id=42, check_run_id=9101, pr_number=7,
        desired_conclusion="success", desired_title="Passed", desired_summary="ok",
    )
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(
        requests.HTTPError("429", response=SimpleNamespace(status_code=429, headers={"Retry-After": "999"}))
    ))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert db.get_github_check_finalization("rl-num")["next_retry_at"] == 1300.0

    # 2. HTTP-date Retry-After (+45s)
    db.enqueue_github_check_finalization(
        outbox_key="rl-date", batch_id="rl-date", job_id="j2", repo_full_name="owner/repo",
        installation_id=42, check_run_id=9102, pr_number=7,
        desired_conclusion="success", desired_title="Passed", desired_summary="ok",
    )
    http_date = formatdate(1045.0, usegmt=True)
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(
        requests.HTTPError("429", response=SimpleNamespace(status_code=429, headers={"Retry-After": http_date}))
    ))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert db.get_github_check_finalization("rl-date")["next_retry_at"] == 1045.0

    # 3. HTTP 403 with X-RateLimit-Reset (+60s)
    db.enqueue_github_check_finalization(
        outbox_key="rl-403", batch_id="rl-403", job_id="j3", repo_full_name="owner/repo",
        installation_id=42, check_run_id=9103, pr_number=7,
        desired_conclusion="success", desired_title="Passed", desired_summary="ok",
    )
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(
        requests.HTTPError("403", response=SimpleNamespace(status_code=403, headers={"X-RateLimit-Reset": "1060"}))
    ))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert db.get_github_check_finalization("rl-403")["next_retry_at"] == 1060.0

    # 4. Malformed header falls back to bounded exponential backoff (2**1 = 2s)
    db.enqueue_github_check_finalization(
        outbox_key="rl-bad", batch_id="rl-bad", job_id="j4", repo_full_name="owner/repo",
        installation_id=42, check_run_id=9104, pr_number=7,
        desired_conclusion="success", desired_title="Passed", desired_summary="ok",
    )
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(
        requests.HTTPError("429", response=SimpleNamespace(status_code=429, headers={"Retry-After": "not-a-date", "X-RateLimit-Reset": "abc"}))
    ))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert db.get_github_check_finalization("rl-bad")["next_retry_at"] == 1002.0


def test_p2_requeue_github_check_finalization_valid_and_invalid(isolated_db, monkeypatch):
    # Missing row
    missing_res = db.requeue_github_check_finalization("does-not-exist")
    assert missing_res == {"requeued": False, "reason": "not_found", "row": None}

    # Pending row is ineligible
    db.enqueue_github_check_finalization(
        outbox_key="rq-1", batch_id="rq-1", job_id="j-rq", repo_full_name="owner/repo",
        installation_id=42, check_run_id=9200, pr_number=7,
        desired_conclusion="failure", desired_title="Incomplete", desired_summary="missing",
    )
    inelig = db.requeue_github_check_finalization("rq-1")
    assert inelig["requeued"] is False
    assert inelig["reason"] == "ineligible_status:pending"

    # Transition to failed_permanent via 404, then re-queue and deliver on same check_run_id
    monkeypatch.setattr(runner_phase3, "complete_check", lambda *a: (_ for _ in ()).throw(
        requests.HTTPError("404", response=SimpleNamespace(status_code=404, headers={}))
    ))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert db.get_github_check_finalization("rq-1")["finalization_status"] == "failed_permanent"

    ok_rq = db.requeue_github_check_finalization("rq-1")
    assert ok_rq["requeued"] is True
    assert ok_rq["row"]["finalization_status"] == "pending"
    assert ok_rq["row"]["retry_count"] == 0
    assert ok_rq["row"]["check_run_id"] == 9200
    assert ok_rq["row"]["desired_conclusion"] == "failure"

    delivered = []
    monkeypatch.setattr(runner_phase3, "complete_check", lambda inst, fn, cid, conc, title, summary: delivered.append((cid, conc)))
    runner_phase3.process_pending_github_check_finalizations(now_ts=1000.0)
    assert delivered == [(9200, "failure")]
    assert db.get_github_check_finalization("rq-1")["finalization_status"] == "synced"
    assert db.requeue_github_check_finalization("rq-1")["reason"] == "ineligible_status:synced"
