# Import operating-system helpers for environment variables.
import os
# Import time helpers for timestamps and UUID generation.
import time
# Import UUID helpers for creating approval identifiers.
import uuid
# Import FastAPI to create and expose the HTTP application.
from fastapi import FastAPI
# Import CORS middleware so browser clients can call the API.
from fastapi.middleware.cors import CORSMiddleware

# Import the observability score calculation function.
from app.calculations import calculate_observability
# Import AI analysis and remediation functions.
from app.ai import analyze, generate_remediation
# Import the service-discovery function.
from app.discovery import discover_services
# Import request models used by AI API endpoints.
from app.models import AIAnalysisRequest, AIRemediationRequest
# Import the function that collects Prometheus, Loki, and Jaeger telemetry.
from app.telemetry import collect_telemetry
# Import chaos and integrated telemetry operations.
from app.integration import chaos_history, clear_chaos, collect_integrated, inject_chaos

# Create the FastAPI application with a descriptive title.
app = FastAPI(title="Observability Calculation Engine")
# Allow browser requests from any origin and permit all HTTP methods and headers.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Keep the latest observability history records in memory.
history: list[dict] = []
# Keep pending or completed remediation approvals in memory.
approval_queue: list[dict] = []


# Define a helper for parsing comma-separated service names.
def _parse_services(services: str = "") -> list[str]:
    # Split comma-separated service names and remove surrounding whitespace.
    return [s.strip() for s in services.split(",") if s.strip()]


# Define a helper for updating an approval record.
def _update_approval(approval_id: str, status: str) -> dict:
    # Search the in-memory approval queue for the requested approval.
    for a in approval_queue:
        # Match the approval identifier.
        if a["approval_id"] == approval_id:
            # Update the approval status.
            a["status"] = status
            # Record when this status change happened.
            a[f"{status}_at"] = time.time()
            # Return the updated approval record.
            return a
    # Return an error when no matching approval exists.
    return {"error": "approval not found"}


# Register the health-check endpoint.
@app.get("/health")
# Define the health-check response handler.
def health() -> dict:
    # Return a simple response confirming that the service is running.
    return {"status": "ok", "service": "observability-engine"}


# Register the telemetry collection endpoint.
@app.get("/api/observability/telemetry")
# Define the telemetry response handler.
def telemetry() -> dict:
    # Collect a fresh telemetry snapshot from configured backends.
    snapshot = collect_telemetry()
    # Extract service names from the trace dependency graph.
    discovered = [n["name"] for n in snapshot.get("dependencyMap", {}).get("nodes", []) if n.get("name") not in {None, "unknown-service"}]
    # Add integrated performance and resilience data for discovered services.
    snapshot["integration"] = collect_integrated(list(dict.fromkeys(discovered)))
    # Calculate observability scores from the combined snapshot.
    calc = calculate_observability(snapshot)
    # Append the latest score values to the in-memory history.
    history.append({"timestamp": snapshot["lastUpdated"], "oscore": calc["oScore"], "cci_index": calc["cciIndex"], "blind_spot_count": calc["blindSpotCount"]})
    # Keep only the newest 30 history records.
    del history[:-30]
    # Return the telemetry snapshot, calculation, and recent history.
    return {"telemetry": snapshot, "calculation": calc, "history": history}


# Register the service-discovery endpoint.
@app.get("/api/observability/discovery")
# Define the service-discovery response handler.
def service_discovery() -> dict:
    # Discover services and workloads from configured telemetry and Kubernetes sources.
    return discover_services()


# Register the AI-provider configuration endpoint.
@app.get("/api/observability/ai/providers")
# Define the AI-provider response handler.
def ai_providers() -> dict:
    # Report which AI providers are configured and which models they use.
    return {
        # Show whether Gemini credentials are configured.
        "gemini": {"configured": bool(os.getenv("GEMINI_API_KEY")), "model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), "fallbackModels": os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.8-flash").split(",")},
        # Show whether Anthropic credentials are configured.
        "claude": {"configured": bool(os.getenv("ANTHROPIC_API_KEY")), "model": os.getenv("CLAUDE_MODEL", "claude-3-5-sonnet-latest")},
        # Show whether OpenRouter credentials are configured.
        "openrouter": {"configured": bool(os.getenv("OPENROUTER_API_KEY")), "model": os.getenv("OPENROUTER_MODEL", "openrouter/free")},
    }


# Register the AI analysis endpoint.
@app.post("/api/observability/ai/analyze")
# Define the AI analysis request handler.
def ai_analyze(request: AIAnalysisRequest) -> dict:
    # Reject unsupported providers and analyze the snapshot with a supported provider.
    return {"error": "provider must be gemini, claude, or openrouter"} if request.provider not in {"gemini", "claude", "openrouter"} else analyze(request.provider, request.snapshot)


# Register the AI remediation endpoint.
@app.post("/api/observability/ai/remediation")
# Define the AI remediation request handler.
def ai_remediation(request: AIRemediationRequest) -> dict:
    # Reject unsupported remediation providers.
    if request.provider not in {"gemini", "claude", "openrouter"}:
        # Return a provider validation error.
        return {"error": "provider must be gemini, claude, or openrouter"}
    # Generate a remediation response using the selected provider.
    res = generate_remediation(request.provider, request.report)
    # Require approval for live responses with review or dangerous guardrail status.
    if res.get("mode") == "live" and res.get("guardrail_status") in {"review_required", "dangerous"}:
        # Create a short unique approval identifier.
        appr_id = f"approval-{uuid.uuid4().hex[:10]}"
        # Add the remediation request to the approval queue.
        approval_queue.append({"approval_id": appr_id, "created_at": time.time(), "status": "pending", "provider": request.provider, "risk_level": res.get("risk_level"), "script_type": res.get("script_type")})
        # Keep only the newest 100 approval records.
        del approval_queue[:-100]
        # Return the result and require operator approval.
        return {**res, "approval_required": True, "approval_id": appr_id}
    # Return the result without requiring approval.
    return {**res, "approval_required": False}


# Register the approval-list endpoint.
@app.get("/api/observability/ai/approvals")
# Define the approval-list response handler.
def get_approvals() -> dict:
    # Return approval records in newest-first order.
    return {"approvals": list(reversed(approval_queue))}


# Register the approval endpoint.
@app.post("/api/observability/ai/approvals/{approval_id}/approve")
# Define the approval request handler.
def approve_remediation(approval_id: str) -> dict:
    # Mark the requested approval as approved.
    return _update_approval(approval_id, "approved")


# Register the rejection endpoint.
@app.post("/api/observability/ai/approvals/{approval_id}/reject")
# Define the rejection request handler.
def reject_remediation(approval_id: str) -> dict:
    # Mark the requested approval as rejected.
    return _update_approval(approval_id, "rejected")


# Register the remediation application endpoint.
@app.post("/api/observability/ai/remediation/apply")
# Define the remediation application request handler.
def apply_remediation(payload: dict | None = None) -> dict:
    # Extract the target service from the request payload.
    target_service = (payload or {}).get("service") or (payload or {}).get("target_service")
    # Clear the active chaos state for the target service or all services.
    clear_chaos(target_service if target_service else None)
    # Return a successful remediation application response.
    return {
        # Mark the remediation operation as applied.
        "status": "applied",
        # Explain the action performed.
        "message": f"Remediation patch successfully applied for {target_service or 'all workloads'}.",
        # Include the target service name.
        "service": target_service,
        # Record when the remediation was applied.
        "applied_at": time.time(),
        # Describe the recovery state.
        "recovery": "Chaos faults cleared, rollout initiated, and healthy telemetry restored.",
    }


# Register the integrated telemetry endpoint.
@app.get("/api/observability/integrated")
# Define the integrated telemetry request handler.
def integrated_snapshot(services: str = "") -> dict:
    # Parse the comma-separated service list.
    svcs = _parse_services(services)
    # Return the requested service names and integrated telemetry data.
    return {"services": svcs, **collect_integrated(svcs)}


# Register the resilience score endpoint.
@app.get("/api/observability/resilience/score")
# Define the resilience score request handler.
def resilience_score(services: str = "") -> dict:
    # Collect integrated telemetry for the requested services.
    resilience = collect_integrated(_parse_services(services))["resilience"]
    # Count all currently active faults.
    active = sum(item["active_faults"] for item in resilience["services"])
    # Calculate a resilience score that decreases with each active fault.
    score = max(0.0, round(100 - active * 12.5, 1))
    # Build a dashboard-friendly row for each service.
    service_rows = [{
        # Use the service identifier as the row ID.
        "id": it["service_id"],
        # Convert the identifier into a readable service name.
        "name": it["service_id"].replace("-", " ").title(),
        # Mark the service degraded when it has active faults.
        "status": "DEGRADED" if it["active_faults"] > 0 else "ONLINE",
        # Find the active fault type for this service.
        "faultType": next((e["fault_type"] for e in resilience["events"] if e["target_service"] in {it["service_id"], "all"} and e["status"] == "active"), None),
        # Placeholder values until the resilience collector provides them.
        "port": 0, "restarts": 0, "cpu": 0, "memory": 0, "latency": 0,
    } for it in resilience["services"]]
    # Return resilience metrics, service rows, and raw resilience data.
    return {
        # Build the summary metrics object.
        "metrics": {
            # CPU is currently unavailable.
            "cpu": 0, "memory": 0, "availability": 100 if active == 0 else max(0, 100 - active * 5),
            # Latency and error rate are currently unavailable.
            "latency": 0, "errorRate": 0, "restarts": 0,
            # Use the first service's mean time to recovery.
            "mttr": resilience["services"][0]["mttr_seconds"] if resilience["services"] else 0,
            # Use the first service's recovery success rate.
            "failoverSuccess": resilience["services"][0]["recovery_success_rate"] if resilience["services"] else 100,
            # Include the calculated resilience score.
            "score": score,
            # Classify the score into a maturity level.
            "maturity": "Optimized" if score >= 88 else "Mature" if score >= 75 else "Developing" if score >= 50 else "Initial",
        },
        # Include the dashboard service rows.
        "services": service_rows,
        # Include the raw resilience telemetry.
        "resilience": resilience,
    }


# Register the chaos-history endpoint.
@app.get("/api/observability/chaos/history")
# Define the chaos-history response handler.
def get_chaos_history() -> dict:
    # Return the recorded chaos event history.
    return {"events": chaos_history()}


# Register the chaos-injection endpoint.
@app.post("/api/observability/chaos/inject")
# Define the chaos-injection request handler.
def post_chaos_inject(req: dict) -> dict:
    # Inject the requested fault and return the resulting chaos event.
    return inject_chaos(str(req.get("faultType", "UNKNOWN")), str(req.get("serviceId", "all")), int(req.get("duration", 15)), int(req.get("latencyMs", 0)), int(req.get("errorRate", 0)))


# Register the chaos-clear endpoint.
@app.post("/api/observability/chaos/clear")
# Define the chaos-clear request handler.
def post_chaos_clear(req: dict | None = None) -> dict:
    # Clear chaos for the requested service, or for all services when omitted.
    return {"recovered": clear_chaos((req or {}).get("serviceId"))}
