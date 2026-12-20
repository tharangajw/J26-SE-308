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


def test_ensure_branch_protection_creates_rule_on_404(monkeypatch):
    from app.github import checks

    calls = []

    class FakeResp:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.text = ""

        def json(self):
            return self._payload

    def fake_get(url, headers=None, timeout=20):
        calls.append(("GET", url))
        return FakeResp(404)

    def fake_put(url, headers=None, json=None, timeout=20):
        calls.append(("PUT", url, json))
        return FakeResp(200, json)

    monkeypatch.setattr(checks, "_headers", lambda inst: {"Authorization": "token x"})
    monkeypatch.setattr(checks.requests, "get", fake_get)
    monkeypatch.setattr(checks.requests, "put", fake_put)

    assert checks.ensure_branch_protection(1, "owner/repo", branch="main") is True
    assert calls[1][0] == "PUT"
    assert calls[1][2]["required_status_checks"]["contexts"] == ["C-Score"]
    assert calls[1][2]["enforce_admins"] is True
