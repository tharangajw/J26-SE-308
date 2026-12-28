"""Entry point: creates the FastAPI app and plugs in all routers.

Run with:  uvicorn app.main:app --reload

Project layout (app/):
  core/      config.py (settings) + db.py (SQLite helpers)
  ml/        scorer.py (Logistic Regression Pipeline -> C-Score)
  phases/    phase1.py (coupling) + phase2.py (blast radius)
  github/    client.py (API auth) + checks.py (check/PR comment) + webhook.py (receiver)
  services/  pipeline.py (runs the full PR analysis) + live_logs.py (in-memory live logs)
  api/       routes.py (health/score) + dashboards.py (dashboard endpoints)
"""
from contextlib import asynccontextmanager
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.dashboards import router as dashboards_router
from app.api.routes import router as basic_router
from app.api.telemetry import router as telemetry_router
from app.core import db
from app.core.config import CORS_ORIGINS
from app.github.webhook import router as webhook_router


def _outbox_recovery_loop(stop_event: threading.Event, interval_s: float = 15.0) -> None:
    from app.phases.runner_phase3 import process_pending_github_check_finalizations

    while not stop_event.is_set():
        try:
            process_pending_github_check_finalizations(limit=10)
        except Exception:
            pass
        stop_event.wait(interval_s)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    db.init_db()
    stop_event = threading.Event()
    worker = threading.Thread(target=_outbox_recovery_loop, args=(stop_event,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop_event.set()
        worker.join(timeout=1.0)


app = FastAPI(title="C-Score Engine", lifespan=_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=("*" not in CORS_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webhook_router)
app.include_router(basic_router)
app.include_router(dashboards_router)
app.include_router(telemetry_router)
db.init_db()  # create SQLite tables on startup
