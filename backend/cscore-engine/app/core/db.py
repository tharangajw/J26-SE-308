"""SQLite database (standard library only). Simple helper functions, no ORM."""
from contextlib import contextmanager
import json
import os
import secrets
import sqlite3

from app.core.config import BASE_DIR, FEATURE_NAMES

DB_PATH = os.environ.get("CSCORE_DB", os.path.join(BASE_DIR, "cscore.db"))


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row  # rows behave like dicts
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def _db_session(commit: bool = False):
    conn = get_conn()
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
            source TEXT DEFAULT 'manual',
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

        -- Phase 3: Pending Dockerfile-less runner-native GitHub Actions jobs
        CREATE TABLE IF NOT EXISTS phase3_runner_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT UNIQUE NOT NULL,
            batch_id TEXT,
            repo_id INTEGER NOT NULL,
            repo_full_name TEXT NOT NULL,
            installation_id INTEGER,
            pr_number INTEGER NOT NULL,
            head_sha TEXT NOT NULL,
            base_branch TEXT DEFAULT 'main',
            service_name TEXT NOT NULL,
            check_id INTEGER,
            central_repo TEXT,
            workflow_file TEXT,
            workflow_run_id INTEGER,
            status TEXT DEFAULT 'pending',
            result_json TEXT,
            error TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        -- Phase 3: Recoverable GitHub Check finalization outbox
        CREATE TABLE IF NOT EXISTS github_check_finalization_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outbox_key TEXT UNIQUE NOT NULL,
            batch_id TEXT,
            job_id TEXT NOT NULL,
            repo_full_name TEXT NOT NULL,
            installation_id INTEGER NOT NULL,
            check_run_id INTEGER NOT NULL,
            pr_number INTEGER,
            desired_conclusion TEXT NOT NULL,
            desired_title TEXT NOT NULL,
            desired_summary TEXT NOT NULL,
            should_post_comment INTEGER DEFAULT 0,
            finalization_status TEXT NOT NULL DEFAULT 'pending',
            retry_count INTEGER NOT NULL DEFAULT 0,
            max_retries INTEGER NOT NULL DEFAULT 6,
            last_error TEXT,
            next_retry_at REAL NOT NULL DEFAULT 0.0,
            lease_owner TEXT,
            lease_expires_at REAL DEFAULT 0.0,
            last_synced_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.commit()
    # Safe migration for existing databases missing is_active, source, or runner job columns
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(repos)").fetchall()]
    if "is_active" not in cols:
        conn.execute("ALTER TABLE repos ADD COLUMN is_active INTEGER DEFAULT 1")
        conn.commit()
    reg_cols = [r["name"] for r in conn.execute("PRAGMA table_info(service_registry)").fetchall()]
    if "source" not in reg_cols:
        conn.execute("ALTER TABLE service_registry ADD COLUMN source TEXT DEFAULT 'manual'")
        conn.commit()
    rj_cols = [r["name"] for r in conn.execute("PRAGMA table_info(phase3_runner_jobs)").fetchall()]
    for col_name, col_def in (
        ("batch_id", "TEXT"),
        ("base_branch", "TEXT DEFAULT 'main'"),
        ("base_sha", "TEXT"),
        ("result_json", "TEXT"),
    ):
        if col_name not in rj_cols:
            conn.execute(f"ALTER TABLE phase3_runner_jobs ADD COLUMN {col_name} {col_def}")
            conn.commit()
    conn.close()


# ---------- repos ----------
def add_repo(full_name, installation_id=None):
    with _db_session(commit=True) as conn:
        conn.execute(
            """INSERT INTO repos (full_name, installation_id, is_active) VALUES (?, ?, 1)
               ON CONFLICT(full_name) DO UPDATE SET
                 installation_id = COALESCE(excluded.installation_id, repos.installation_id),
                 is_active = 1""",
            (full_name, installation_id),
        )
        row = conn.execute("SELECT * FROM repos WHERE full_name=?", (full_name,)).fetchone()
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
    with _db_session(commit=True) as conn:
        rows = conn.execute("SELECT id FROM repos WHERE full_name=?", (full_name,)).fetchall()
        _purge_repo_records(conn, [r["id"] for r in rows])
        conn.execute("UPDATE repos SET is_active=0 WHERE full_name=?", (full_name,))


def deactivate_installation(installation_id):
    """Mark all repositories for an uninstalled GitHub App installation inactive and purge their data."""
    with _db_session(commit=True) as conn:
        rows = conn.execute("SELECT id FROM repos WHERE installation_id=?", (installation_id,)).fetchall()
        _purge_repo_records(conn, [r["id"] for r in rows])
        conn.execute("UPDATE repos SET is_active=0 WHERE installation_id=?", (installation_id,))


def get_active_repos():
    """Return currently connected/active repositories (newest first)."""
    with _db_session() as conn:
        rows = conn.execute("SELECT * FROM repos WHERE is_active=1 ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def sync_active_repos(installed_repos: list[dict]):
    """Reconcile local DB active flags with GitHub's live installed repositories list."""
    active_names = {r["full_name"] for r in installed_repos}
    with _db_session(commit=True) as conn:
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
    return active_names


def get_repo_by_id(repo_id):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM repos WHERE id=?", (repo_id,)).fetchone()
    return dict(row) if row else None


def get_repo(full_name):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM repos WHERE full_name=?", (full_name,)).fetchone()
    return dict(row) if row else None


def create_api_key(repo_id):
    key = secrets.token_hex(16)
    with _db_session(commit=True) as conn:
        conn.execute("UPDATE repos SET api_key=? WHERE id=?", (key, repo_id))
    return key


def get_repo_by_api_key(api_key):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM repos WHERE api_key=?", (api_key,)).fetchone()
    return dict(row) if row else None


# ---------- service registry ----------
def add_dependency(repo_id, consumer, provider, source: str = "manual") -> bool:
    with _db_session(commit=True) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO service_registry (repo_id, consumer, provider, source) VALUES (?,?,?,?)",
            (repo_id, consumer, provider, source),
        )
        inserted = cur.rowcount > 0
    return inserted


def remove_dependency(repo_id, consumer, provider) -> bool:
    with _db_session(commit=True) as conn:
        cur = conn.execute(
            "DELETE FROM service_registry WHERE repo_id=? AND consumer=? AND provider=?",
            (repo_id, consumer, provider),
        )
        deleted = cur.rowcount > 0
    return deleted


def get_auto_discovered_dependencies(repo_id) -> set[tuple[str, str]]:
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT consumer, provider FROM service_registry WHERE repo_id=? AND source='auto_compose'",
            (repo_id,),
        ).fetchall()
    return {(r["consumer"], r["provider"]) for r in rows}


def get_consumers(repo_id, provider):
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT consumer FROM service_registry WHERE repo_id=? AND provider=?",
            (repo_id, provider),
        ).fetchall()
    return [r["consumer"] for r in rows]


def get_all_dependencies(repo_id):
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT consumer, provider FROM service_registry WHERE repo_id=?", (repo_id,)
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- deploy events (Phase 1) ----------
def add_deploy_event(repo_id, service_name, commit_sha, services_touched):
    with _db_session(commit=True) as conn:
        conn.execute(
            "INSERT INTO deploy_events (repo_id, service_name, commit_sha, services_touched) VALUES (?,?,?,?)",
            (repo_id, service_name, commit_sha, json.dumps(services_touched)),
        )


def get_deploy_events(repo_id, service_name, days=30):
    with _db_session() as conn:
        rows = conn.execute(
            """SELECT * FROM deploy_events
               WHERE repo_id=? AND service_name=? AND timestamp >= datetime('now', ?)""",
            (repo_id, service_name, f"-{days} days"),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- telemetry (Phase 3) ----------
def add_telemetry(repo_id, service_name, metric, value):
    with _db_session(commit=True) as conn:
        conn.execute(
            "INSERT INTO telemetry (repo_id, service_name, metric, value) VALUES (?,?,?,?)",
            (repo_id, service_name, metric, value),
        )


def get_latest_telemetry(repo_id, service_name):
    """Most recent value of every metric for a service -> {metric: value}."""
    with _db_session() as conn:
        rows = conn.execute(
            """SELECT metric, value FROM telemetry
               WHERE repo_id=? AND service_name=? ORDER BY id ASC""",
            (repo_id, service_name),
        ).fetchall()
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
    with _db_session(commit=True) as conn:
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


def get_canary_runs(repo_id=None, limit=20):
    """Fetch recent Phase 3 canary runs ordered newest first (active repos only unless repo_id given)."""
    with _db_session() as conn:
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
    return [dict(r) for r in rows]


# ---------- results ----------
def save_run(repo_id, pr_number, commit_sha, service_name, result):
    with _db_session(commit=True) as conn:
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


def get_runs(repo_id=None, limit=50):
    with _db_session() as conn:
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
    return [dict(r) for r in rows]


# ---------- Phase 3 runner-native pending jobs ----------
def create_runner_job(
    job_id: str,
    repo_id: int,
    repo_full_name: str,
    installation_id: int | None,
    pr_number: int,
    head_sha: str,
    service_name: str,
    base_branch: str = "main",
    base_sha: str | None = None,
    batch_id: str | None = None,
    check_id: int | None = None,
    central_repo: str = "",
    workflow_file: str = "",
    status: str = "pending",
) -> dict:
    with _db_session(commit=True) as conn:
        conn.execute(
            """INSERT INTO phase3_runner_jobs
               (job_id, batch_id, repo_id, repo_full_name, installation_id, pr_number, head_sha,
                base_branch, base_sha, service_name, check_id, central_repo, workflow_file, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                job_id, batch_id, repo_id, repo_full_name, installation_id, pr_number,
                head_sha, base_branch or "main", base_sha, service_name, check_id, central_repo, workflow_file, status,
            ),
        )
        row = conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone()
    return dict(row)


def update_runner_job(
    job_id: str,
    status: str | None = None,
    workflow_run_id: int | None = None,
    check_id: int | None = None,
    result_json: str | None = None,
    error: str | None = None,
):
    with _db_session(commit=True) as conn:
        conn.execute(
            """UPDATE phase3_runner_jobs SET
                 status = COALESCE(?, status),
                 workflow_run_id = COALESCE(?, workflow_run_id),
                 check_id = COALESCE(?, check_id),
                 result_json = COALESCE(?, result_json),
                 error = COALESCE(?, error),
                 updated_at = CURRENT_TIMESTAMP
               WHERE job_id = ?""",
            (status, workflow_run_id, check_id, result_json, error, job_id),
        )


def get_runner_job(job_id: str) -> dict | None:
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def find_runner_job_by_run_id(workflow_run_id: int) -> dict | None:
    with _db_session() as conn:
        row = conn.execute(
            "SELECT * FROM phase3_runner_jobs WHERE workflow_run_id=? ORDER BY id DESC LIMIT 1",
            (workflow_run_id,),
        ).fetchone()
    return dict(row) if row else None


def get_runner_jobs_by_batch(batch_id: str) -> list[dict]:
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM phase3_runner_jobs WHERE batch_id=? ORDER BY service_name ASC, id ASC",
            (batch_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def advance_runner_job_progress(
    job_id: str,
    stage: str,
    stage_order: dict[str, int],
    *,
    details: str | None = None,
    workflow_run_id: int | None = None,
    updated_at_iso: str | None = None,
) -> dict:
    """Atomically advance a job's progress stage if active and monotonic (no regression)."""
    with _db_session(commit=False) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                conn.rollback()
                return {"found": False, "accepted": False, "changed": False, "reason": "unknown_job"}
            job = dict(row)
            if job.get("status") not in ("pending", "dispatched"):
                conn.rollback()
                return {"found": True, "accepted": False, "changed": False, "reason": f"job_not_active:{job.get('status')}", "job": job}

            existing_data = {}
            if job.get("result_json"):
                try:
                    parsed = json.loads(job["result_json"])
                    if isinstance(parsed, dict):
                        existing_data = parsed
                except json.JSONDecodeError:
                    existing_data = {}

            prev_prog = existing_data.get("_progress") if isinstance(existing_data.get("_progress"), dict) else {}
            prev_stage = prev_prog.get("stage")
            prev_details = prev_prog.get("details")
            new_idx = stage_order.get(stage, -1)
            prev_idx = stage_order.get(prev_stage, -1)

            if prev_stage is not None and new_idx < prev_idx:
                conn.rollback()
                return {
                    "found": True,
                    "accepted": False,
                    "changed": False,
                    "reason": f"out_of_order_regression:{prev_stage}->{stage}",
                    "job": job,
                }

            changed = (prev_stage != stage) or ((details or None) != (prev_details or None))
            if changed:
                existing_data["_progress"] = {
                    "stage": stage,
                    "details": details,
                    "updated_at": updated_at_iso,
                }
                conn.execute(
                    """UPDATE phase3_runner_jobs SET
                         workflow_run_id = COALESCE(?, workflow_run_id),
                         result_json = ?,
                         updated_at = CURRENT_TIMESTAMP
                       WHERE job_id = ?""",
                    (workflow_run_id, json.dumps(existing_data), job_id),
                )
            elif workflow_run_id and not job.get("workflow_run_id"):
                conn.execute(
                    "UPDATE phase3_runner_jobs SET workflow_run_id=?, updated_at=CURRENT_TIMESTAMP WHERE job_id=?",
                    (workflow_run_id, job_id),
                )

            batch_id = job.get("batch_id")
            if batch_id:
                peers = [
                    dict(r) for r in conn.execute(
                        "SELECT * FROM phase3_runner_jobs WHERE batch_id=? ORDER BY service_name ASC, id ASC",
                        (batch_id,),
                    ).fetchall()
                ]
            else:
                peers = [dict(conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone())]
            conn.commit()
            return {"found": True, "accepted": True, "changed": changed, "job": job, "peers": peers}
        except Exception:
            conn.rollback()
            raise


def finish_runner_job_and_claim_finalization(
    job_id: str,
    *,
    status: str,
    workflow_run_id: int | None = None,
    result_json: str | None = None,
    error: str | None = None,
) -> dict:
    """Atomically finalize a job if not already terminal, and claim batch finalization exactly once."""
    with _db_session(commit=False) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                conn.rollback()
                return {"found": False, "already_terminal": False, "claimed_finalization": False}
            job = dict(row)
            if job.get("status") in ("completed", "failed"):
                conn.rollback()
                return {"found": True, "already_terminal": True, "claimed_finalization": False, "job": job}

            conn.execute(
                """UPDATE phase3_runner_jobs SET
                     status = ?,
                     workflow_run_id = COALESCE(?, workflow_run_id),
                     result_json = COALESCE(?, result_json),
                     error = COALESCE(?, error),
                     updated_at = CURRENT_TIMESTAMP
                   WHERE job_id = ?""",
                (status, workflow_run_id, result_json, error, job_id),
            )

            batch_id = job.get("batch_id")
            if not batch_id:
                updated_job = dict(conn.execute("SELECT * FROM phase3_runner_jobs WHERE job_id=?", (job_id,)).fetchone())
                conn.commit()
                return {
                    "found": True,
                    "already_terminal": False,
                    "claimed_finalization": True,
                    "job": updated_job,
                    "peers": [updated_job],
                }

            peers = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM phase3_runner_jobs WHERE batch_id=? ORDER BY service_name ASC, id ASC",
                    (batch_id,),
                ).fetchall()
            ]
            if any(p.get("status") in ("pending", "dispatched") for p in peers):
                conn.commit()
                return {
                    "found": True,
                    "already_terminal": False,
                    "claimed_finalization": False,
                    "job": job,
                    "peers": peers,
                }

            already_claimed = False
            for p in peers:
                if p.get("result_json"):
                    try:
                        pdata = json.loads(p["result_json"])
                        if isinstance(pdata, dict) and pdata.get("_batch_finalized"):
                            already_claimed = True
                            break
                    except json.JSONDecodeError:
                        pass

            if already_claimed:
                conn.commit()
                return {
                    "found": True,
                    "already_terminal": False,
                    "claimed_finalization": False,
                    "job": job,
                    "peers": peers,
                }

            cur_rj = {}
            if result_json:
                try:
                    parsed = json.loads(result_json)
                    if isinstance(parsed, dict):
                        cur_rj = parsed
                except json.JSONDecodeError:
                    cur_rj = {}
            cur_rj["_batch_finalized"] = True
            conn.execute(
                "UPDATE phase3_runner_jobs SET result_json=? WHERE job_id=?",
                (json.dumps(cur_rj), job_id),
            )
            peers = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM phase3_runner_jobs WHERE batch_id=? ORDER BY service_name ASC, id ASC",
                    (batch_id,),
                ).fetchall()
            ]
            conn.commit()
            return {
                "found": True,
                "already_terminal": False,
                "claimed_finalization": True,
                "job": job,
                "peers": peers,
            }
        except Exception:
            conn.rollback()
            raise


def get_stale_runner_jobs(max_age_seconds: int = 900) -> list[dict]:
    with _db_session() as conn:
        rows = conn.execute(
            """SELECT * FROM phase3_runner_jobs
               WHERE status IN ('pending', 'dispatched')
                 AND created_at <= datetime('now', ?)""",
            (f"-{int(max_age_seconds)} seconds",),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- GitHub Check finalization outbox ----------
def enqueue_github_check_finalization(
    *,
    outbox_key: str,
    batch_id: str | None,
    job_id: str,
    repo_full_name: str,
    installation_id: int,
    check_run_id: int,
    pr_number: int | None,
    desired_conclusion: str,
    desired_title: str,
    desired_summary: str,
    should_post_comment: bool = False,
    max_retries: int = 6,
) -> dict:
    """Persist GitHub Check finalization intent idempotently before external API delivery."""
    with _db_session(commit=True) as conn:
        conn.execute(
            """INSERT INTO github_check_finalization_outbox (
                 outbox_key, batch_id, job_id, repo_full_name, installation_id,
                 check_run_id, pr_number, desired_conclusion, desired_title,
                 desired_summary, should_post_comment, finalization_status,
                 retry_count, max_retries, next_retry_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, 0.0)
               ON CONFLICT(outbox_key) DO UPDATE SET
                 batch_id = COALESCE(excluded.batch_id, github_check_finalization_outbox.batch_id),
                 job_id = excluded.job_id,
                 check_run_id = github_check_finalization_outbox.check_run_id,
                 desired_conclusion = excluded.desired_conclusion,
                 desired_title = excluded.desired_title,
                 desired_summary = excluded.desired_summary,
                 should_post_comment = excluded.should_post_comment,
                 updated_at = CURRENT_TIMESTAMP
               WHERE github_check_finalization_outbox.finalization_status != 'synced'""",
            (
                outbox_key, batch_id, job_id, repo_full_name, int(installation_id),
                int(check_run_id), pr_number, desired_conclusion, desired_title,
                desired_summary, 1 if should_post_comment else 0, int(max_retries),
            ),
        )
        row = conn.execute(
            "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
            (outbox_key,),
        ).fetchone()
        return dict(row)


def get_github_check_finalization(outbox_key: str) -> dict | None:
    with _db_session() as conn:
        row = conn.execute(
            "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
            (outbox_key,),
        ).fetchone()
        return dict(row) if row else None


def claim_due_github_check_finalizations(
    worker_id: str,
    *,
    limit: int = 10,
    lease_seconds: float = 120.0,
    now_ts: float | None = None,
) -> list[dict]:
    """Atomically claim due pending/expired-lease outbox rows for exclusive delivery."""
    import time as _time
    now = _time.time() if now_ts is None else float(now_ts)
    lease_until = now + lease_seconds
    claimed: list[dict] = []
    with _db_session(commit=False) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                """SELECT * FROM github_check_finalization_outbox
                   WHERE finalization_status IN ('pending', 'in_progress')
                     AND next_retry_at <= ?
                     AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
                   ORDER BY next_retry_at ASC, id ASC
                   LIMIT ?""",
                (now, now, int(limit)),
            ).fetchall()
            for r in rows:
                conn.execute(
                    """UPDATE github_check_finalization_outbox
                       SET finalization_status='in_progress',
                           lease_owner=?,
                           lease_expires_at=?,
                           updated_at=CURRENT_TIMESTAMP
                       WHERE id=?""",
                    (worker_id, lease_until, r["id"]),
                )
                updated = conn.execute(
                    "SELECT * FROM github_check_finalization_outbox WHERE id=?",
                    (r["id"],),
                ).fetchone()
                claimed.append(dict(updated))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return claimed


def mark_github_check_finalization_synced(outbox_key: str, worker_id: str) -> None:
    from datetime import datetime, timezone
    synced_at = datetime.now(timezone.utc).isoformat()
    with _db_session(commit=True) as conn:
        conn.execute(
            """UPDATE github_check_finalization_outbox
               SET finalization_status='synced',
                   last_synced_at=?,
                   last_error=NULL,
                   lease_owner=NULL,
                   lease_expires_at=0.0,
                   updated_at=CURRENT_TIMESTAMP
               WHERE outbox_key=? AND (lease_owner IS NULL OR lease_owner=?)""",
            (synced_at, outbox_key, worker_id),
        )


def mark_github_check_finalization_retry(
    outbox_key: str,
    worker_id: str,
    *,
    error: str,
    retry_after_s: float | None = None,
    permanent: bool = False,
    now_ts: float | None = None,
) -> dict | None:
    import time as _time
    now = _time.time() if now_ts is None else float(now_ts)
    with _db_session(commit=True) as conn:
        row = conn.execute(
            "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
            (outbox_key,),
        ).fetchone()
        if not row:
            return None
        new_count = int(row["retry_count"] or 0) + 1
        max_r = int(row["max_retries"] or 6)
        if permanent or new_count >= max_r:
            status = "failed_permanent"
            next_at = float(now)
        else:
            status = "pending"
            delay = min(300.0, max(0.0, float(retry_after_s))) if retry_after_s is not None else min(300.0, 2.0 ** new_count)
            next_at = now + delay
        conn.execute(
            """UPDATE github_check_finalization_outbox
               SET finalization_status=?,
                   retry_count=?,
                   last_error=?,
                   next_retry_at=?,
                   lease_owner=NULL,
                   lease_expires_at=0.0,
                   updated_at=CURRENT_TIMESTAMP
               WHERE outbox_key=? AND (lease_owner IS NULL OR lease_owner=?)""",
            (status, new_count, error[:500], next_at, outbox_key, worker_id),
        )
        updated = conn.execute(
            "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
            (outbox_key,),
        ).fetchone()
        return dict(updated) if updated else None


def requeue_github_check_finalization(outbox_key: str) -> dict:
    """Safely re-queue a `failed_permanent` outbox row without creating a new Check Run."""
    with _db_session(commit=False) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
                (outbox_key,),
            ).fetchone()
            if not row:
                conn.rollback()
                return {"requeued": False, "reason": "not_found", "row": None}
            current = dict(row)
            if current.get("finalization_status") != "failed_permanent":
                conn.rollback()
                return {
                    "requeued": False,
                    "reason": f"ineligible_status:{current.get('finalization_status')}",
                    "row": current,
                }
            conn.execute(
                """UPDATE github_check_finalization_outbox
                   SET finalization_status='pending',
                       retry_count=0,
                       next_retry_at=0.0,
                       lease_owner=NULL,
                       lease_expires_at=0.0,
                       last_error=NULL,
                       updated_at=CURRENT_TIMESTAMP
                   WHERE outbox_key=? AND finalization_status='failed_permanent'""",
                (outbox_key,),
            )
            updated = dict(
                conn.execute(
                    "SELECT * FROM github_check_finalization_outbox WHERE outbox_key=?",
                    (outbox_key,),
                ).fetchone()
            )
            conn.commit()
            return {"requeued": True, "reason": "requeued", "row": updated}
        except Exception:
            conn.rollback()
            raise
