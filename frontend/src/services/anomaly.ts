/**
 * Client adapter for the Python FastAPI Isolation Forest Anomaly Engine (:8000).
 * Normalizes live service telemetry into the 4D feature vector [cpu, memory, p95_latency, error_rate]
 * and forwards container uptime so the 90s cold-start pre-filter can suppress warmup noise.
 */
export interface AnomalyInferenceRequest {
  service_id: string;
  feature_vector: [number, number, number, number]; // [cpu_norm, memory_norm, p95_latency_norm, error_rate]
  pod_uptime_sec?: number;
}

export interface FeatureAttributions {
  cpuPercent: number;
  memoryPercent: number;
  latencyPercent: number;
  errorPercent: number;
  dominantDriver: string;
}

export interface AnomalyInferenceResponse {
  is_anomaly: boolean;
  anomaly_score: number;
  decision_function_score: number;
  prefiltered: boolean;
  reason: string;
  service_id: string;
  feature_attributions?: FeatureAttributions;
}

export interface AnomalyServiceHealth {
  status: string;
  model_trained: boolean;
  model_source?: string;
  trained_samples_count?: number;
  contamination?: number;
  benchmark_summary?: {
    dataset?: string;
    trainExperiments?: number;
    testExperiments?: number;
    precision?: number;
    recall?: number;
    f1Score?: number;
    rocAuc?: number;
    coldStartFilterAccuracyPercent?: number;
    causalRollingF1?: number;
  } | null;
}

export interface ServiceAnomalyEvaluation {
  serviceId: string;
  prediction: AnomalyInferenceResponse;
  rawMetrics: {
    cpuMillicores: number;
    memoryMB: number;
    p95LatencyMs: number;
    errorCount: number;
    uptimeSeconds: number;
  };
  normalizedFeatures: {
    cpuNorm: number;
    memoryNorm: number;
    latencyNorm: number;
    errorRate: number;
  };
  evaluatedAt: string;
}

const ANOMALY_BASE_URL = '/api/anomaly';

async function fetchAnomalyJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${ANOMALY_BASE_URL}${path}`, options);
  if (!response.ok) {
    throw new Error(`Anomaly service responded with status ${response.status}`);
  }

  return response.json();
}

export class AnomalyService {
  /**
   * Health check for FastAPI Anomaly Detection service on port 8000
   */
  static async checkHealth(): Promise<AnomalyServiceHealth> {
    return fetchAnomalyJson<AnomalyServiceHealth>('/health');
  }

  /**
   * Directly call Isolation Forest /predict endpoint with 4D feature vector
   */
  static async predict(req: AnomalyInferenceRequest): Promise<AnomalyInferenceResponse> {
    return fetchAnomalyJson<AnomalyInferenceResponse>('/predict', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    });
  }

  /**
   * Evaluates anomaly status for a service by fetching live telemetry and passing through ML model
   */
  static async evaluateService(serviceId: string): Promise<ServiceAnomalyEvaluation> {
    let cpuMillicores = 0;
    let memoryMB = 0;
    let p95LatencyMs = 0;
    let errorCount = 0;
    let uptimeSeconds = 0.0;
    let hasUptimeFromSource = false;

    // 1. Check latest live telemetry pushed to FastAPI (e.g. from load test runner)
    try {
      const latest = await fetchAnomalyJson<{
        service_id: string;
        feature_vector: [number, number, number, number] | null;
        pod_uptime_sec?: number;
        prediction?: {
          raw_metrics?: {
            cpuUsageMillicores?: number;
            memoryUsageMB?: number;
            p95LatencyMs?: number;
            errorRate?: number;
          };
        };
      }>(`/latest/${encodeURIComponent(serviceId)}`);
      if (latest && Array.isArray(latest.feature_vector) && latest.feature_vector.length === 4) {
        const rawMet = latest.prediction?.raw_metrics;
        cpuMillicores = rawMet?.cpuUsageMillicores ?? Math.round(latest.feature_vector[0] * 1000);
        memoryMB = rawMet?.memoryUsageMB ?? Math.round(latest.feature_vector[1] * 512);
        p95LatencyMs = rawMet?.p95LatencyMs ?? parseFloat((latest.feature_vector[2] * 200).toFixed(1));
        errorCount = Math.round(latest.feature_vector[3] * 10);
        if (latest.pod_uptime_sec !== undefined && latest.pod_uptime_sec !== null) {
          uptimeSeconds = latest.pod_uptime_sec;
          hasUptimeFromSource = true;
        }
      }
    } catch {
      // ignore if /latest not available
    }

    // 2. Fetch live telemetry snapshot from Telemetry Collector (:8787) for real metrics & container uptime
    if ((cpuMillicores === 0 && memoryMB === 0 && p95LatencyMs === 0) || !hasUptimeFromSource) {
      let snapshotRes: Response | null = null;
      try {
        const res = await fetch(`/api/telemetry/snapshot?services=${encodeURIComponent(serviceId)}`);
        if (res.ok) snapshotRes = res;
      } catch {
        // try direct fallback
      }

      if (!snapshotRes) {
        try {
          const res = await fetch(`http://localhost:8787/api/telemetry/snapshot?services=${encodeURIComponent(serviceId)}`);
          if (res.ok) snapshotRes = res;
        } catch {
          snapshotRes = null;
        }
      }

      if (snapshotRes && snapshotRes.ok) {
        try {
          const snapJson = await snapshotRes.json();
          const s = snapJson?.snapshots?.find((item: any) => item.serviceId === serviceId);
          if (s) {
            if (cpuMillicores === 0 && memoryMB === 0 && p95LatencyMs === 0) {
              cpuMillicores = s.prometheus?.cpuUsageMillicores || 0;
              memoryMB = s.prometheus?.memoryUsageMB || 0;
              p95LatencyMs = s.prometheus?.p95LatencyMs || s.prometheus?.avgResponseTimeMs || 0;
              errorCount = s.loki?.errorCount || 0;
            }
            if (typeof s.k8s?.uptimeSeconds === 'number' && (s.sources?.kubernetes || s.k8s.uptimeSeconds > 0)) {
              uptimeSeconds = s.k8s.uptimeSeconds;
              hasUptimeFromSource = true;
            }
          }
        } catch {
          // ignore parse errors
        }
      }
    }

    // 3. Normalize raw telemetry to [0.0, 1.0] using the same bounds as pscore_engine.py
    //    (1000m CPU, 512MB RAM, 200ms P95 latency, 10 Loki errors)
    const cpuNorm = Math.min(1.0, Math.max(0.0, cpuMillicores / 1000.0));
    const memoryNorm = Math.min(1.0, Math.max(0.0, memoryMB / 512.0));
    const latencyNorm = Math.min(1.0, Math.max(0.0, p95LatencyMs / 200.0));
    const errorRate = Math.min(1.0, Math.max(0.0, errorCount / 10.0));

    const featureVector: [number, number, number, number] = [
      parseFloat(cpuNorm.toFixed(3)),
      parseFloat(memoryNorm.toFixed(3)),
      parseFloat(latencyNorm.toFixed(3)),
      parseFloat(errorRate.toFixed(3)),
    ];

    // 4. Run Isolation Forest inference with pod uptime for 90s startup noise suppression
    const prediction = await this.predict({
      service_id: serviceId,
      feature_vector: featureVector,
      pod_uptime_sec: uptimeSeconds,
    });

    return {
      serviceId,
      prediction,
      rawMetrics: {
        cpuMillicores,
        memoryMB,
        p95LatencyMs,
        errorCount,
        uptimeSeconds,
      },
      normalizedFeatures: {
        cpuNorm: featureVector[0],
        memoryNorm: featureVector[1],
        latencyNorm: featureVector[2],
        errorRate: featureVector[3],
      },
      evaluatedAt: new Date().toLocaleTimeString(),
    };
  }
}
