from app.phases import phase1


def test_service_of():
    assert phase1.service_of("order-service/src/a.js") == "order-service"
    assert phase1.service_of("README.md") is None
    assert phase1.service_of(".github/workflows/ci.yml") is None


def test_phase1_features(monkeypatch):
    def fake_gh_get(installation_id, path, params=None):
        if path.endswith("/commits"):
            return [{"sha": "a"}, {"sha": "b"}, {"sha": "c"}, {"sha": "d"}]
        if path.endswith("/commits/a") or path.endswith("/commits/b"):  # co-deploys
            return {"files": [{"filename": "book-service/x.js"}, {"filename": "order-service/y.js"}]}
        return {"files": [{"filename": "book-service/x.js"}]}

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)
    f = phase1.get_phase1_features(1, "o/r", "book-service")
    assert f["co_deploy_rate"] == 0.5
    assert f["commit_freq"] == 4


def test_comment_or_doc_only_patch():
    comment_patch = "@@ -10,2 +10,3 @@\n public class Owner {}\n+// just a comment\n"
    reordered_import_patch = "@@ -15,2 +15,2 @@\n-import com.fasterxml.jackson.annotation.JsonIgnore;\n+import com.fasterxml.jackson.annotation.JsonIgnore;\n+// comment\n"
    removed_import_patch = "@@ -15,2 +15,1 @@\n-import com.fasterxml.jackson.annotation.JsonIgnore;\n"
    code_patch = "@@ -10,2 +10,3 @@\n public class Owner {}\n+return restTemplate.getForObject(url, String.class);\n"
    assert phase1.is_comment_or_doc_only_patch("svc/src/Owner.java", comment_patch) is True
    assert phase1.is_comment_or_doc_only_patch("svc/src/Owner.java", reordered_import_patch) is True
    assert phase1.is_comment_or_doc_only_patch("svc/src/Owner.java", removed_import_patch) is False
    assert phase1.is_comment_or_doc_only_patch("svc/README.md", "@@ -1 +1 @@\n+docs") is True
    assert phase1.is_comment_or_doc_only_patch("svc/src/Owner.java", code_patch) is False


def test_get_pr_service_changes(monkeypatch):
    def fake_gh_get(installation_id, path, params=None):
        return [
            {
                "filename": "spring-petclinic-api-gateway/src/Owner.java",
                "patch": "@@ -1,1 +1,2 @@\n+// comment only\n",
            },
            {
                "filename": "spring-petclinic-visits-service/src/Visit.java",
                "patch": "@@ -1,1 +1,2 @@\n+int x = 1;\n",
            },
        ]

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)
    changes = phase1.get_pr_service_changes(1, "o/r", 1)
    assert changes == {
        "spring-petclinic-api-gateway": False,
        "spring-petclinic-visits-service": True,
    }


def test_noise_commit_and_min_commits_guard(monkeypatch):
    assert phase1.is_noise_commit({"parents": [{}, {}]}) is True
    assert phase1.is_noise_commit({"author": {"type": "Bot", "login": "dependabot[bot]"}}) is True
    assert phase1.is_noise_commit({"commit": {"message": "Merge pull request #12 from main"}}) is True
    assert phase1.is_noise_commit({"parents": [{}], "author": {"type": "User", "login": "dev"}, "commit": {"message": "feat: add endpoint"}}) is False

    def fake_gh_get(installation_id, path, params=None):
        if path.endswith("/commits"):
            return [
                {"sha": "1", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "c1"}},
                {"sha": "2", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "c2"}},
                {"sha": "3", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "c3"}},
                {"sha": "4", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "c4"}},
                {"sha": "5", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "c5"}},
                {"sha": "bot", "parents": [{}], "author": {"type": "Bot", "login": "dependabot[bot]"}, "commit": {"message": "bump"}},
                {"sha": "bulk", "parents": [{}], "author": {"login": "dev"}, "commit": {"message": "bulk"}},
            ]
        if path.endswith("/commits/bulk"):
            return {"files": [{"filename": f"s{i}/a.java"} for i in range(6)]}
        if path.endswith(("/commits/1", "/commits/2", "/commits/3")):
            return {"files": [{"filename": "svc-a/a.java"}, {"filename": "svc-b/b.java"}]}
        return {"files": [{"filename": "svc-a/a.java"}]}

    monkeypatch.setattr(phase1, "gh_get", fake_gh_get)
    f = phase1.get_phase1_features(1, "o/r", "svc-a")
    assert f["commit_freq"] == 6  # bot filtered out; bulk still in commit_freq
    assert f["co_deploy_rate"] == 0.6  # 3 / 5 non-bulk commits
    assert f["coupling_index"] == 0.6  # counted >= 5 -> uses co_deploy_rate
