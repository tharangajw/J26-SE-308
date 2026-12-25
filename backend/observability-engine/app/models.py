# Allow model fields to contain arbitrary JSON-compatible values.
from typing import Any

# Request models define the validated contract for observability AI endpoints.
# Provide Pydantic's base model and default-field helper.
from pydantic import BaseModel, Field


# Define the telemetry snapshot accepted by the observability API.
class TelemetrySnapshot(BaseModel):
    # Store numeric metric values.
    metrics: dict[str, float]
    # Store log information of any JSON shape.
    logs: dict[str, Any]
    # Store numeric trace values.
    traces: dict[str, float]
    # Store whether each telemetry source is connected.
    sources: dict[str, bool]
    # Store the snapshot collection timestamp.
    lastUpdated: str


# Define the calculated observability result.
class ObservabilityCalculation(BaseModel):
    # Store the overall observability score.
    oScore: float
    # Store the CCI index.
    cciIndex: int
    # Store the number of blind spots.
    blindSpotCount: int
    # Store the overall status.
    status: str
    # Store the maturity level.
    maturity: str
    # Store AHP weighting details.
    ahp: dict[str, Any]
    # Store CCI calculation details.
    cciData: dict[str, Any]
    # Store individual score components.
    scoreBreakdown: dict[str, float]


# Define the complete observability API response.
class ObservabilityResponse(BaseModel):
    # Include the collected telemetry.
    telemetry: TelemetrySnapshot
    # Include the calculated observability values.
    calculation: ObservabilityCalculation
    # Include recent history records, initialized to an empty list.
    history: list[dict[str, Any]] = Field(default_factory=list)


# Define the request body for AI analysis.
class AIAnalysisRequest(BaseModel):
    # Select the AI provider.
    provider: str = "gemini"
    # Include the telemetry snapshot to analyze.
    snapshot: dict[str, Any] = Field(default_factory=dict)


# Define the request body for AI remediation.
class AIRemediationRequest(BaseModel):
    # Select the AI provider.
    provider: str = "gemini"
    # Include the report used to generate remediation.
    report: dict[str, Any] = Field(default_factory=dict)
