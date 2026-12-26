import hashlib
import hmac
import json
import os
import tempfile

os.environ["CSCORE_DB"] = os.path.join(tempfile.mkdtemp(), "test_wh.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import GITHUB_WEBHOOK_SECRET  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_rejects_bad_signature():
    r = client.post("/webhook/github", content=b"{}", headers={"X-Hub-Signature-256": "sha256=bad"})
    assert r.status_code == 401


def test_accepts_installation_event():
    payload = {
        "action": "created",
        "installation": {"id": 99},
        "repositories": [{"full_name": "tharangajw/demo"}],
    }
    body = json.dumps(payload).encode()
    r = client.post(
        "/webhook/github",
        content=body,
        headers={"X-Hub-Signature-256": _sign(body), "X-GitHub-Event": "installation"},
    )
    assert r.status_code == 200
    from app.core import db
    assert db.get_repo("tharangajw/demo")["installation_id"] == 99


def test_merged_pr_records_deploy_event_and_notifies_telemetry(monkeypatch):
    sent = []

    class DummyResponse:
        ok = True
        status_code = 200

    def fake_get_pr_services(installation_id, full_name, pr_number):
        assert installation_id == 99
        assert full_name == "tharangajw/demo"
        assert pr_number == 42
        return ["order-service", "user-service"]

    def fake_post(url, json=None, timeout=5):
        sent.append((url, json))
        return DummyResponse()

    monkeypatch.setattr("app.services.deployments.get_pr_services", fake_get_pr_services)
    monkeypatch.setattr("app.services.deployments.requests.post", fake_post)

    payload = {
        "action": "closed",
        "installation": {"id": 99},
        "repository": {"full_name": "tharangajw/demo"},
        "pull_request": {
            "number": 42,
            "merged": True,
            "merge_commit_sha": "a1b2c3d4e5f67890",
            "base": {"ref": "main"},
            "head": {"sha": "11111112222222"},
            "merged_by": {"login": "tharangajw"},
        },
    }
    body = json.dumps(payload).encode()
    r = client.post(
        "/webhook/github",
        content=body,
        headers={"X-Hub-Signature-256": _sign(body), "X-GitHub-Event": "pull_request"},
    )
    assert r.status_code == 200

    from app.core import db
    repo = db.get_repo("tharangajw/demo")
    events = db.get_deploy_events(repo["id"], "order-service", days=1)
    assert any(e["commit_sha"] == "a1b2c3d4e5f67890" for e in events)

    assert len(sent) == 1
    url, body_json = sent[0]
    assert url.endswith("/api/telemetry/drift/deployments")
    assert body_json["services"] == ["order-service", "user-service"]
    assert body_json["version"] == "PR #42 · a1b2c3d"
    assert body_json["prNumber"] == 42
    assert body_json["branch"] == "main"


def test_push_to_main_records_deploy_event_and_notifies_telemetry(monkeypatch):
    sent = []

    class DummyResponse:
        ok = True
        status_code = 200

    def fake_post(url, json=None, timeout=5):
        sent.append((url, json))
        return DummyResponse()

    monkeypatch.setattr("app.services.deployments.requests.post", fake_post)

    payload = {
        "ref": "refs/heads/main",
        "after": "9f8e7d6c5b4a3210",
        "deleted": False,
        "installation": {"id": 99},
        "repository": {"full_name": "tharangajw/demo"},
        "pusher": {"name": "bhagya"},
        "commits": [
            {
                "id": "9f8e7d6c5b4a3210",
                "added": ["book-service/src/cache.ts"],
                "modified": ["gateway/index.ts"],
                "removed": [],
            }
        ],
    }
    body = json.dumps(payload).encode()
    r = client.post(
        "/webhook/github",
        content=body,
        headers={"X-Hub-Signature-256": _sign(body), "X-GitHub-Event": "push"},
    )
    assert r.status_code == 200

    from app.core import db
    repo = db.get_repo("tharangajw/demo")
    events = db.get_deploy_events(repo["id"], "book-service", days=1)
    assert any(e["commit_sha"] == "9f8e7d6c5b4a3210" for e in events)

    assert len(sent) == 1
    url, body_json = sent[0]
    assert url.endswith("/api/telemetry/drift/deployments")
    assert body_json["services"] == ["book-service", "gateway"]
    assert body_json["version"] == "Commit 9f8e7d6 (main)"
    assert body_json["branch"] == "main"
