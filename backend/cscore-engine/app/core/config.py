"""Central settings. Values can be overridden with environment variables."""
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_env_file():
    """Tiny .env reader (KEY=VALUE per line) so we need no extra library."""
    path = os.path.join(BASE_DIR, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

MODEL_PATH = os.path.join(BASE_DIR, "models", "xgboost_c_score_model.pkl")
SCALER_PATH = os.path.join(BASE_DIR, "models", "minmax_scaler.pkl")

# EXACT feature order the XGBoost model & MinMaxScaler were trained with.
# Note: 'coupling_index' here is the raw interaction (commit_freq * co_deploy_rate, max=25.306),
# distinct from the normalized [0,1] advisory_coupling_index used in Phase 1 & dashboards.
MODEL_FEATURES = [
    "commit_freq", "co_deploy_rate", "coupling_index",
    "api_changes", "downstream_count", "blast_radius",
    "max_call_depth", "sync_call_count", "error_rate_pct", "pod_restarts",
]

# GitHub App
GITHUB_APP_ID = os.environ.get("GITHUB_APP_ID", "")
GITHUB_WEBHOOK_SECRET = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
GITHUB_PRIVATE_KEY_PATH = os.path.join(
    BASE_DIR, os.environ.get("GITHUB_PRIVATE_KEY_PATH", "github-app.pem")
)

# Telemetry Collector (Latency Drift Deployment Notifications)
TELEMETRY_COLLECTOR_URL = os.environ.get(
    "TELEMETRY_COLLECTOR_URL", "http://localhost:8787"
).rstrip("/")
DEPLOY_BRANCHES = {
    b.strip()
    for b in os.environ.get("DEPLOY_BRANCHES", "main,master,dev").split(",")
    if b.strip()
}

# C-Score (0-100% scale) > THRESHOLD -> High Risk (pipeline fails)
THRESHOLD = float(os.environ.get("CSCORE_THRESHOLD", 28.9))

# CORS allowed origins (comma-separated, defaults to local dev origins; '*' disables credentials)
CORS_ORIGINS = [
    o.strip()
    for o in os.environ.get(
        "CSCORE_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if o.strip()
]

# Dockerfile-less runner-native Phase 3 (central GitHub Actions workflow + ephemeral KinD)
RUNNER_PHASE3_ENABLED = os.environ.get("CSCORE_RUNNER_PHASE3_ENABLED", "").lower() == "true"
CENTRAL_WORKFLOW_REPO = os.environ.get("CSCORE_CENTRAL_WORKFLOW_REPO", "")
CENTRAL_WORKFLOW_FILE = os.environ.get("CSCORE_CENTRAL_WORKFLOW_FILE", "cscore-runner-phase3.yml")
CENTRAL_WORKFLOW_REF = os.environ.get("CSCORE_CENTRAL_WORKFLOW_REF", "main")
RUNNER_CALLBACK_SECRET = os.environ.get("CSCORE_RUNNER_CALLBACK_SECRET", "")
RUNNER_JOB_TIMEOUT_SECONDS = int(os.environ.get("CSCORE_RUNNER_JOB_TIMEOUT_SECONDS", 900))

# Strict Shadow Mode for candidate research models (disabled by default; never alters production decisions)
SHADOW_MODELS_ENABLED = os.environ.get("CSCORE_SHADOW_MODELS_ENABLED", "").lower() == "true"
SHADOW_MODEL_DIR = os.environ.get(
    "CSCORE_SHADOW_MODEL_DIR", os.path.join(BASE_DIR, "research", "model-evaluation")
)

# EXACT 10 raw features persisted in feature_runs & accepted by /score.
# Note: cpu_spike_pct and mem_spike_pct are NOT in MODEL_FEATURES; they govern Phase 3 SLO checks.
FEATURE_NAMES = [
    "commit_freq",       # Phase 1
    "co_deploy_rate",    # Phase 1
    "api_changes",       # Phase 2
    "downstream_count",  # Phase 2
    "max_call_depth",    # Phase 3
    "sync_call_count",   # Phase 3
    "cpu_spike_pct",     # Phase 3
    "mem_spike_pct",     # Phase 3
    "error_rate_pct",    # Phase 3
    "pod_restarts",      # Phase 3
]


def compute_advisory_coupling_index(commit_freq: float, co_deploy_rate: float) -> float:
    """Normalized [0, 1] Phase 1 advisory coupling index (distinct from ML model coupling_index)."""
    return round(0.5 * min(commit_freq / 24.0, 1.0) + 0.5 * co_deploy_rate, 3)
