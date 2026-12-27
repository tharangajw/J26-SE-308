"""Receives GitHub webhooks (PR opened / pushed / app installed)."""
import hashlib
import hmac
import json

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request

from app.core import db
from app.core.config import GITHUB_WEBHOOK_SECRET
from app.services.pipeline import run_pipeline

router = APIRouter()


def verify_signature(body: bytes, signature: str) -> bool:
    """GitHub signs every webhook with our secret (HMAC SHA-256). Fail closed if secret is unset."""
    if not GITHUB_WEBHOOK_SECRET or not signature:
        return False
    expected = "sha256=" + hmac.new(GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/webhook/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str = Header(default=""),
    x_hub_signature_256: str = Header(default=""),
):
    body = await request.body()
    if not verify_signature(body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
    print(f"[webhook] event={x_github_event} action={payload.get('action')}")

    # Client installed, updated, or uninstalled the GitHub App
    if x_github_event == "installation":
        installation_id = payload["installation"]["id"]
        if payload.get("action") == "deleted":
            db.deactivate_installation(installation_id)
            print(f"[webhook] deactivated installation {installation_id}")
        else:
            for r in payload.get("repositories") or []:
                db.add_repo(r["full_name"], installation_id)
                print(f"[webhook] connected repo {r['full_name']}")

    elif x_github_event == "installation_repositories":
        installation_id = payload["installation"]["id"]
        for r in payload.get("repositories_added") or []:
            db.add_repo(r["full_name"], installation_id)
            print(f"[webhook] connected repo {r['full_name']}")
        for r in payload.get("repositories_removed") or []:
            db.deactivate_repo(r["full_name"])
            print(f"[webhook] removed repo {r['full_name']}")

    # New / updated Pull Request -> start the C-Score analysis
    elif x_github_event == "pull_request" and payload.get("action") in (
        "opened", "synchronize", "reopened"
    ):
        pr = payload["pull_request"]
        full_name = payload["repository"]["full_name"]
        repo = db.add_repo(full_name, payload["installation"]["id"])
        from app.services.live_logs import start_webhook_session
        start_webhook_session(pr["number"], full_name, pr["head"]["sha"], payload.get("action", "opened"))

        # Run pipeline synchronously in one ordered background task so Phase 2
        # dependency discovery completes before downstream consumers are queried.
        base_sha = (pr.get("base") or {}).get("sha")
        background_tasks.add_task(
            run_pipeline, repo, pr["number"], pr["head"]["sha"], pr["base"]["ref"], base_sha=base_sha
        )

    elif x_github_event == "workflow_run" and payload.get("action") == "completed":
        wf_run = payload.get("workflow_run") or {}
        run_id = wf_run.get("id")
        central_repo = (payload.get("repository") or {}).get("full_name", "")
        if isinstance(run_id, int) and central_repo:
            from app.phases.runner_phase3 import correlate_workflow_run_completion

            background_tasks.add_task(correlate_workflow_run_completion, central_repo, run_id)

    return {"received": True}
