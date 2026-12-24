"""SQLite database (standard library only). Simple helper functions, no ORM."""
import json
import os
import secrets
import sqlite3

from app.core.config import BASE_DIR, FEATURE_NAMES

DB_PATH = os.environ.get("CSCORE_DB", os.path.join(BASE_DIR, "cscore.db"))


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts
    return conn


def init_db():
    """Create all tables (safe to call many times)."""
    conn = get_conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS repos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT UNIQUE NOT NULL,      -- e.g. "client/order-service"
            installation_id INTEGER,             -- GitHub App installation
            api_key TEXT,                        -- for telemetry ingestion
            is_active INTEGER DEFAULT 1,         -- 1 = currently installed/active, 0 = removed
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        -- Phase 1: history of changes/deployments per service
        CREATE TABLE IF NOT EXISTS deploy_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo_id INTEGER NOT NULL,
            service_name TEXT NOT NULL,
            commit_sha TEXT,
            services_touched TEXT,               -- JSON list, >1 means co-deploy
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP
        );

        -- Phase 2: who calls whom (consumer -> provider)
        CREATE TABLE IF NOT EXISTS service_registry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo_id INTEGER NOT NULL,
            consumer TEXT NOT NULL,
            provider TEXT NOT NULL,
            UNIQUE(repo_id, consumer, provider)
        );

        -- Phase 3: raw runtime metrics pushed by OpenTelemetry collector
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo_id INTEGER NOT NULL,
            service_name TEXT,
            metric TEXT NOT NULL,                -- e.g. "max_call_depth"
            value REAL NOT NULL,
            ts TEXT DEFAULT CURRENT_TIMESTAMP
        );

        -- Final result of every PR analysis
        CREATE TABLE IF NOT EXISTS feature_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo_id INTEGER NOT NULL,
            pr_number INTEGER,
            commit_sha TEXT,
            service_name TEXT,
            features TEXT,                       -- JSON of the 10 features
            blast_radius REAL,
            cscore REAL,
            decision TEXT,                       -- LOW_RISK / HIGH_RISK
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        -- Phase 3: Ephemeral Canary Sandbox runs & aggregated OTel/Prometheus snapshots
        CREATE TABLE IF NOT EXISTS canary_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo_id INTEGER NOT NULL,
            pr_number INTEGER,
            service_name TEXT NOT NULL,
            sandbox_id TEXT,
            trace_spans TEXT,                    -- JSON list of trace spans
            prometheus_metrics TEXT,             -- JSON dict of Prometheus/K8s metrics
            features TEXT,                       -- JSON of 6 Phase 3 numeric features
            cscore REAL,
            decision TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.commit()
    # Safe migration for existing databases missing is_active column
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(repos)").fetchall()]
    if "is_active" not in cols:
        conn.execute("ALTER TABLE repos ADD COLUMN is_active INTEGER DEFAULT 1")
        conn.commit()
    conn.close()


# ---------- repos ----------
def add_repo(full_name, installation_id=None):
    conn = get_conn()
    conn.execute(
        """INSERT INTO repos (full_name, installation_id, is_active) VALUES (?, ?, 1)
           ON CONFLICT(full_name) DO UPDATE SET
             installation_id = COALESCE(excluded.installation_id, repos.installation_id),
             is_active = 1""",
        (full_name, installation_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM repos WHERE full_name=?", (full_name,)).fetchone()
    conn.close()
    return dict(row)


def _purge_repo_records(conn, repo_ids: list[int]):
    """Delete historical runs, telemetry, deploy events, and dependencies for removed repos."""
    if not repo_ids:
        return
    placeholders = ",".join("?" for _ in repo_ids)
    for table in ("feature_runs", "canary_runs", "telemetry", "deploy_events", "service_registry"):
        conn.execute(f"DELETE FROM {table} WHERE repo_id IN ({placeholders})", repo_ids)


def deactivate_repo(full_name):
    """Mark a repository inactive and purge its historical data when removed from GitHub App."""
    conn = get_conn()
    rows = conn.execute("SELECT id FROM repos WHERE full_name=?", (full_name,)).fetchall()
    _purge_repo_records(conn, [r["id"] for r in rows])
    conn.execute("UPDATE repos SET is_active=0 WHERE full_name=?", (full_name,))
    conn.commit()
    conn.close()


def deactivate_installation(installation_id):
    """Mark all repositories for an uninstalled GitHub App installation inactive and purge their data."""
    conn = get_conn()
    rows = conn.execute("SELECT id FROM repos WHERE installation_id=?", (installation_id,)).fetchall()
    _purge_repo_records(conn, [r["id"] for r in rows])
    conn.execute("UPDATE repos SET is_active=0 WHERE installation_id=?", (installation_id,))
    conn.commit()
    conn.close()


def get_active_repos():
    """Return currently connected/active repositories (newest first)."""
    conn = get_conn()
    rows = conn.execute("SELECT * FROM repos WHERE is_active=1 ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def sync_active_repos(installed_repos: list[dict]):
    """Reconcile local DB active flags with GitHub's live installed repositories list."""
    active_names = {r["full_name"] for r in installed_repos}
    conn = get_conn()
    all_rows = conn.execute("SELECT id, full_name FROM repos").fetchall()
    removed_ids = [r["id"] for r in all_rows if r["full_name"] not in active_names]
    _purge_repo_records(conn, removed_ids)
    conn.execute("UPDATE repos SET is_active=0")
    for r in installed_repos:
        conn.execute(
            """INSERT INTO repos (full_name, installation_id, is_active) VALUES (?, ?, 1)
               ON CONFLICT(full_name) DO UPDATE SET
                 installation_id = COALESCE(excluded.installation_id, repos.installation_id),
                 is_active = 1""",
            (r["full_name"], r["installation_id"]),
        )
    conn.commit()
    conn.close()
    return active_names


def get_repo(full_name):
    conn = get_conn()
    row = conn.execute("SELECT * FROM repos WHERE full_name=?", (full_name,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_api_key(repo_id):
    key = secrets.token_hex(16)
    conn = get_conn()
    conn.execute("UPDATE repos SET api_key=? WHERE id=?", (key, repo_id))
    conn.commit()
    conn.close()
    return key


def get_repo_by_api_key(api_key):
    conn = get_conn()
    row = conn.execute("SELECT * FROM repos WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return dict(row) if row else None


# ---------- service registry ----------
def add_dependency(repo_id, consumer, provider) -> bool:
    conn = get_conn()
    cur = conn.execute(
        "INSERT OR IGNORE INTO service_registry (repo_id, consumer, provider) VALUES (?,?,?)",
        (repo_id, consumer, provider),
    )
    conn.commit()
    inserted = cur.rowcount > 0
    conn.close()
    return inserted


def remove_dependency(repo_id, consumer, provider) -> bool:
    conn = get_conn()
    cur = conn.execute(
        "DELETE FROM service_registry WHERE repo_id=? AND consumer=? AND provider=?",
        (repo_id, consumer, provider),
    )
    conn.commit()
    deleted = cur.rowcount > 0
    conn.close()
    return deleted


def get_consumers(repo_id, provider):
    conn = get_conn()
    rows = conn.execute(
        "SELECT consumer FROM service_registry WHERE repo_id=? AND provider=?",
        (repo_id, provider),
    ).fetchall()
    conn.close()
    return [r["consumer"] for r in rows]


def get_all_dependencies(repo_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT consumer, provider FROM service_registry WHERE repo_id=?", (repo_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- deploy events (Phase 1) ----------
def add_deploy_event(repo_id, service_name, commit_sha, services_touched):
    conn = get_conn()
    conn.execute(
        "INSERT INTO deploy_events (repo_id, service_name, commit_sha, services_touched) VALUES (?,?,?,?)",
        (repo_id, service_name, commit_sha, json.dumps(services_touched)),
    )
    conn.commit()
    conn.close()


def get_deploy_events(repo_id, service_name, days=30):
    conn = get_conn()
    rows = conn.execute(
        """SELECT * FROM deploy_events
           WHERE repo_id=? AND service_name=? AND timestamp >= datetime('now', ?)""",
        (repo_id, service_name, f"-{days} days"),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- telemetry (Phase 3) ----------
def add_telemetry(repo_id, service_name, metric, value):
    conn = get_conn()
    conn.execute(
        "INSERT INTO telemetry (repo_id, service_name, metric, value) VALUES (?,?,?,?)",
        (repo_id, service_name, metric, value),
    )
    conn.commit()
    conn.close()


def get_latest_telemetry(repo_id, service_name):
    """Most recent value of every metric for a service -> {metric: value}."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT metric, value FROM telemetry
           WHERE repo_id=? AND service_name=? ORDER BY id ASC""",
        (repo_id, service_name),
    ).fetchall()
    conn.close()
    return {r["metric"]: r["value"] for r in rows}  # later rows overwrite earlier


def save_canary_run(
    repo_id,
    service_name,
    features,
    pr_number=None,
    sandbox_id=None,
    trace_spans=None,
    prometheus_metrics=None,
    cscore=None,
    decision=None,
):
    """Persist an aggregated Phase 3 canary telemetry snapshot and optional C-Score."""
    conn = get_conn()
    conn.execute(
        """INSERT INTO canary_runs
           (repo_id, pr_number, service_name, sandbox_id, trace_spans, prometheus_metrics, features, cscore, decision)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            repo_id,
            pr_number,
            service_name,
            sandbox_id or "ephemeral-sandbox",
            json.dumps(trace_spans or []),
            json.dumps(prometheus_metrics or {}),
            json.dumps(features or {}),
            cscore,
            decision,
        ),
    )
    conn.commit()
    conn.close()


def get_canary_runs(repo_id=None, limit=20):
    """Fetch recent Phase 3 canary runs ordered newest first (active repos only unless repo_id given)."""
    conn = get_conn()
    if repo_id:
        rows = conn.execute(
            "SELECT * FROM canary_runs WHERE repo_id=? ORDER BY id DESC LIMIT ?",
            (repo_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT c.* FROM canary_runs c
               JOIN repos r ON c.repo_id = r.id
               WHERE r.is_active = 1
               ORDER BY c.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- results ----------
def save_run(repo_id, pr_number, commit_sha, service_name, result):
    conn = get_conn()
    conn.execute(
        """INSERT INTO feature_runs
           (repo_id, pr_number, commit_sha, service_name, features, blast_radius, cscore, decision)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            repo_id, pr_number, commit_sha, service_name,
            json.dumps({k: result["features"].get(k) for k in FEATURE_NAMES}),
            result.get("blast_radius", 0), result["cscore"], result["decision"],
        ),
    )
    conn.commit()
    conn.close()


def get_runs(repo_id=None, limit=50):
    conn = get_conn()
    if repo_id:
        rows = conn.execute(
            "SELECT * FROM feature_runs WHERE repo_id=? ORDER BY id DESC LIMIT ?", (repo_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT f.* FROM feature_runs f
               JOIN repos r ON f.repo_id = r.id
               WHERE r.is_active = 1
               ORDER BY f.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
