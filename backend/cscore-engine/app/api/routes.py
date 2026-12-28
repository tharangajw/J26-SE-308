"""Basic endpoints: health check and manual C-Score scoring."""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.ml.scorer import predict_cscore

router = APIRouter()


class Features(BaseModel):
    commit_freq: Optional[float] = None
    co_deploy_rate: Optional[float] = None
    api_changes: Optional[float] = None
    downstream_count: Optional[float] = None
    max_call_depth: Optional[float] = None
    sync_call_count: Optional[float] = None
    cpu_spike_pct: Optional[float] = 0
    mem_spike_pct: Optional[float] = 0
    error_rate_pct: Optional[float] = None
    pod_restarts: Optional[float] = None


@router.get("/health")
def health():
    return {"status": "ok"}


@router.post("/score")
def score(features: Features):
    try:
        result = predict_cscore(features.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result["blast_radius"] = float(features.api_changes) * float(features.downstream_count)
    return result
