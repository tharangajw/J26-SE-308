import os
import tempfile

# Use a temporary DB file so tests never touch the real database.
os.environ["CSCORE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from app.core import db  # noqa: E402


def test_db_flow():
    db.init_db()

    repo = db.add_repo("client/shop", installation_id=123)
    key = db.create_api_key(repo["id"])
    assert db.get_repo_by_api_key(key)["full_name"] == "client/shop"

    db.add_dependency(repo["id"], "order-service", "book-service")
    db.add_dependency(repo["id"], "gateway", "book-service")
    assert sorted(db.get_consumers(repo["id"], "book-service")) == ["gateway", "order-service"]

    db.add_deploy_event(repo["id"], "book-service", "abc", ["book-service", "order-service"])
    assert len(db.get_deploy_events(repo["id"], "book-service")) == 1

    db.add_telemetry(repo["id"], "book-service", "max_call_depth", 4)
    assert db.get_latest_telemetry(repo["id"], "book-service")["max_call_depth"] == 4

    result = {"features": {"commit_freq": 1}, "blast_radius": 6, "cscore": 72.5, "decision": "HIGH_RISK"}
    db.save_run(repo["id"], 7, "abc", "book-service", result)
    assert db.get_runs(repo["id"])[0]["decision"] == "HIGH_RISK"

    # Repo switching: deactivating old repo hides its runs from active dashboards
    repo_b = db.add_repo("client/new-shop", installation_id=456)
    db.save_run(repo_b["id"], 1, "def", "payment-service", {"features": {"commit_freq": 2}, "blast_radius": 0, "cscore": 8.0, "decision": "LOW_RISK"})
    db.deactivate_repo("client/shop")
    active_runs = db.get_runs()
    assert len(active_runs) == 1
    assert active_runs[0]["service_name"] == "payment-service"

    # Reconnecting old repo starts completely fresh (no stale data)
    reconnected = db.add_repo("client/shop", installation_id=123)
    assert db.get_runs(reconnected["id"]) == []
