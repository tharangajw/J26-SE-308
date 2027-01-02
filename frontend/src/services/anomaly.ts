/**
 * Client adapter for the Python FastAPI Isolation Forest Anomaly Engine (:8000).
 * Delegates live normalization and inference to the backend FeatureNormalizer Single Source of Truth
 * (per-service CPU/RAM limits, per-service Latency SLO, and HTTP FailedRequests/TotalRequests error rate,
 * keeping Loki error logs strictly separated as diagnostics) so Anomaly Page scores stay 100% aligned
 * with the Composite P-Score page.
 */
export interface NormalizationProfile {
  cpuLimitMillicores: number;
  memoryLimitMB: number;
  latencySloMs: number;
  source?: string;
}

export interface NormalizationConfigResponse {
  schema_version?: string;
  features?: string[];
  defaults?: NormalizationProfile;
  serviceProfiles?: Record<string, NormalizationProfile>;
}

export interface AnomalyDiagnostics {
  oomEvents?: number;
  networkPacketDrops?: number;
  networkReceiveErrors?: number;
  memoryFailures?: number;
  lokiErrorLogs?: number;
  lokiTotalLogs?: number;
  hasInfraFaults?: boolean;
}

export interface AnomalyInferenceRequest {
  service_id: string;
  feature_vector: [number, number, number, number]; // [cpu_utilization, memory_utilization, p95_latency_ratio, request_error_rate]
  feature_names?: string[];
  schema_version?: string;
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
  status?: string;
  inference_mode?: string;
  feature_attributions?: FeatureAttributions;
}

export interface AnomalyServiceHealth {
  status: string;
  model_trained: boolean;
  model_source?: string;
  promoted_model_type?: string;
  causal_rolling_promoted?: boolean;
  schema_version?: string;
  schema_features?: string[];
  trained_samples_count?: number;
  contamination?: number;
  benchmark_summary?: {
    dataset?: string;
    promotedModel?: string;
    trainExperiments?: number;
    testExperiments?: number;
    precision?: number;
    recall?: number;
    f1Score?: number;
    rocAuc?: number;
    falsePositiveReductionPercent?: number;
    causalFalsePositiveReductionPercent?: number;
    canonicalFalsePositiveReductionPercent?: number;
    coldStartFilterAccuracyPercent?: number;
    causalRollingF1?: number;
    canonicalRollingF1?: number;
  } | null;
}

export interface ServiceAnomalyEvaluation {
  serviceId: string;
  hasTelemetry?: boolean;
  prediction: AnomalyInferenceResponse;
  rawMetrics: {
    cpuMillicores: number;
    memoryMB: number;
    p95LatencyMs: number;
    errorCount: number;
    totalRequests?: number;
    lokiErrorLogs?: number;
    uptimeSeconds: number;
  };
  normalizedFeatures: {
    cpuNorm: number;
    memoryNorm: number;
    latencyNorm: number;
    errorRate: number;
  };
  normalizationProfile: NormalizationProfile;
  diagnostics?: AnomalyDiagnostics;
  evaluatedAt: string;
}

const ANOMALY_BASE_URL = '/api/anomaly';
const CANONICAL_FEATURES = [
  'cpu_utilization',
  'memory_utilization',
  'p95_latency_ratio',
  'request_error_rate',
];
const FALLBACK_DEFAULT_PROFILE: NormalizationProfile = {
  cpuLimitMillicores: 1000.0,
  memoryLimitMB: 512.0,
  latencySloMs: 200.0,
  source: 'schema_default',
};

function canonicalServiceKey(serviceId: string): string {
  const clean = String(serviceId || '').trim().toLowerCase();
  if (!clean) return '';
  return clean.replace(/-\d+$/, '') || clean;
}

function clamp01(val: number): number {
  if (!Number.isFinite(val)) return 0;
  return Math.min(1.0, Math.max(0.0, val));
}

async function fetchAnomalyJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${ANOMALY_BASE_URL}${path}`, options);
  if (!response.ok) {
    throw new Error(`Anomaly service responded with status ${response.status}`);
  }
  return response.json();
}

export class AnomalyService {
  private static cachedNormConfig: { fetchedAt: number; data: NormalizationConfigResponse } | null = null;

  /**
   * Health check for FastAPI Anomaly Detection service on port 8000
   */
  static async checkHealth(): Promise<AnomalyServiceHealth> {
    return fetchAnomalyJson<AnomalyServiceHealth>('/health');
  }

  /**
   * Fetches backend centralized FeatureNormalizer defaults and per-service limit/SLO profiles.
   */
  static async getNormalizationConfig(forceRefresh = false): Promise<NormalizationConfigResponse | null> {
    const now = Date.now();
    if (!forceRefresh && this.cachedNormConfig && now - this.cachedNormConfig.fetchedAt < 30_000) {
      return this.cachedNormConfig.data;
    }
    try {
      const data = await fetchAnomalyJson<NormalizationConfigResponse>('/config/normalization');
      this.cachedNormConfig = { fetchedAt: now, data };
      return data;
    } catch {
      return this.cachedNormConfig?.data ?? null;
    }
  }

  /**
   * Resolves the backend Single-Source-of-Truth normalization profile for a service.
   */
  static async resolveServiceProfile(
    serviceId: string,
    liveOverride?: Partial<NormalizationProfile>
  ): Promise<NormalizationProfile> {
    const cfg = await this.getNormalizationConfig();
    const rawKey = serviceId.trim().toLowerCase();
    const canonKey = canonicalServiceKey(serviceId);
    const profiles = cfg?.serviceProfiles || {};
    const matched = profiles[rawKey] || profiles[canonKey] || cfg?.defaults || FALLBACK_DEFAULT_PROFILE;

    return {
      cpuLimitMillicores:
        liveOverride?.cpuLimitMillicores && liveOverride.cpuLimitMillicores > 0
          ? liveOverride.cpuLimitMillicores
          : matched.cpuLimitMillicores > 0
          ? matched.cpuLimitMillicores
          : FALLBACK_DEFAULT_PROFILE.cpuLimitMillicores,
      memoryLimitMB:
        liveOverride?.memoryLimitMB && liveOverride.memoryLimitMB > 0
          ? liveOverride.memoryLimitMB
          : matched.memoryLimitMB > 0
          ? matched.memoryLimitMB
          : FALLBACK_DEFAULT_PROFILE.memoryLimitMB,
      latencySloMs:
        liveOverride?.latencySloMs && liveOverride.latencySloMs > 0
          ? liveOverride.latencySloMs
          : matched.latencySloMs > 0
          ? matched.latencySloMs
          : FALLBACK_DEFAULT_PROFILE.latencySloMs,
      source: liveOverride?.source || matched.source || 'schema_default',
    };
  }

  /**
   * Normalizes raw metrics strictly using a service's resolved per-service limits/SLO
   * and request-based HTTP error rate (matching feature_normalizer.py).
   */
  static normalizeRawWithProfile(
    raw: {
      cpuMillicores: number;
      memoryMB: number;
      p95LatencyMs: number;
      errorRate?: number;
      failedRequests?: number;
      totalRequests?: number;
    },
    profile: NormalizationProfile
  ): { cpuNorm: number; memoryNorm: number; latencyNorm: number; errorRate: number } {
    const cpuLimit = profile.cpuLimitMillicores > 0 ? profile.cpuLimitMillicores : FALLBACK_DEFAULT_PROFILE.cpuLimitMillicores;
    const memLimit = profile.memoryLimitMB > 0 ? profile.memoryLimitMB : FALLBACK_DEFAULT_PROFILE.memoryLimitMB;
    const latSlo = profile.latencySloMs > 0 ? profile.latencySloMs : FALLBACK_DEFAULT_PROFILE.latencySloMs;

    const reqErrRate =
      typeof raw.errorRate === 'number'
        ? clamp01(raw.errorRate)
        : raw.totalRequests && raw.totalRequests > 0 && typeof raw.failedRequests === 'number'
        ? clamp01(raw.failedRequests / raw.totalRequests)
        : 0.0;

    return {
      cpuNorm: parseFloat(clamp01(raw.cpuMillicores / cpuLimit).toFixed(4)),
      memoryNorm: parseFloat(clamp01(raw.memoryMB / memLimit).toFixed(4)),
      latencyNorm: parseFloat(clamp01(raw.p95LatencyMs / latSlo).toFixed(4)),
      errorRate: parseFloat(reqErrRate.toFixed(4)),
    };
  }

  /**
   * Directly call Isolation Forest /predict endpoint with validated 4D feature vector
   */
  static async predict(req: AnomalyInferenceRequest): Promise<AnomalyInferenceResponse> {
    return fetchAnomalyJson<AnomalyInferenceResponse>('/predict', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        feature_names: CANONICAL_FEATURES,
        ...req,
      }),
    });
  }

  /**
   * Evaluates anomaly status for a service using the backend Single Source of Truth
   * (/anomaly/evaluate/{service_id} -> /pscore/evaluate fallback -> /config/normalization + snapshot)
   * so results match the Composite P-Score page identically and never mix Loki logs into ErrorRate.
   */
  static async evaluateService(
    serviceId: string,
    podUptimeOverride?: number
  ): Promise<ServiceAnomalyEvaluation> {
    // 1. Primary path: backend read-only /anomaly/evaluate/{service_id} (exact FeatureNormalizer + pscore_engine parity)
    try {
      const qs =
        podUptimeOverride !== undefined
          ? `?pod_uptime_sec=${encodeURIComponent(String(podUptimeOverride))}`
          : '';
      const backendEval = await fetchAnomalyJson<{
        serviceId: string;
        hasTelemetry?: boolean;
        prediction: AnomalyInferenceResponse;
        rawMetrics: ServiceAnomalyEvaluation['rawMetrics'];
        normalizedFeatures: ServiceAnomalyEvaluation['normalizedFeatures'];
        normalizationProfile: NormalizationProfile;
        diagnostics?: AnomalyDiagnostics;
      }>(`/anomaly/evaluate/${encodeURIComponent(serviceId)}${qs}`);

      if (backendEval && backendEval.prediction && backendEval.normalizedFeatures) {
        return {
          ...backendEval,
          normalizationProfile: backendEval.normalizationProfile || FALLBACK_DEFAULT_PROFILE,
          evaluatedAt: new Date().toLocaleTimeString(),
        };
      }
    } catch {
      // Fall through to /pscore/evaluate if running against an older backend container
    }

    // 2. Fallback 1: Read directly from /pscore/evaluate (same backend FeatureNormalizer & anomaly score)
    try {
      const pscoreRes = await fetchAnomalyJson<{
        serviceEvaluations?: Array<{
          serviceId: string;
          hasTelemetry?: boolean;
          normalizationProfile?: NormalizationProfile;
          diagnostics?: AnomalyDiagnostics;
          normalizedFeatures?: ServiceAnomalyEvaluation['normalizedFeatures'];
          apdexAndTail?: { httpErrorRate?: number };
          mlInferenceMode?: string;
          mlInferenceStatus?: string;
          signals?: {
            anomalyScore?: number;
            decisionFunctionScore?: number;
            anomalyReason?: string;
            isAnomaly?: boolean;
            prefiltered?: boolean;
            featureAttributions?: FeatureAttributions;
            observedRps?: number;
            successfulRps?: number;
          };
          rawMetrics?: {
            cpuUsageMillicores?: number;
            memoryUsageMB?: number;
            p95LatencyMs?: number;
            httpErrorRate?: number;
            failedRequests?: number;
            totalRequests?: number;
            errorCount?: number;
            uptimeSeconds?: number;
          };
        }>;
      }>(`/pscore/evaluate?services=${encodeURIComponent(serviceId)}`);

      const svcEval =
        pscoreRes?.serviceEvaluations?.find((e) => e.serviceId === serviceId) ||
        pscoreRes?.serviceEvaluations?.[0];

      if (svcEval) {
        const profile = await this.resolveServiceProfile(serviceId, svcEval.normalizationProfile);
        const raw = svcEval.rawMetrics || {};
        const sigs = svcEval.signals || {};
        const cpuMillicores = Number(raw.cpuUsageMillicores ?? 0);
        const memoryMB = Number(raw.memoryUsageMB ?? 0);
        const p95LatencyMs = Number(raw.p95LatencyMs ?? 0);
        const httpErrRate =
          typeof raw.httpErrorRate === 'number'
            ? raw.httpErrorRate
            : typeof svcEval.apdexAndTail?.httpErrorRate === 'number'
            ? svcEval.apdexAndTail.httpErrorRate
            : sigs.observedRps && sigs.observedRps > 0 && typeof sigs.successfulRps === 'number'
            ? clamp01(1 - sigs.successfulRps / sigs.observedRps)
            : 0;

        const normalizedFeatures =
          svcEval.normalizedFeatures ||
          this.normalizeRawWithProfile(
            {
              cpuMillicores,
              memoryMB,
              p95LatencyMs,
              errorRate: httpErrRate,
            },
            profile
          );

        const uptimeSeconds =
          podUptimeOverride !== undefined ? podUptimeOverride : Number(raw.uptimeSeconds ?? 0);

        const prediction: AnomalyInferenceResponse =
          podUptimeOverride !== undefined
            ? await this.predict({
                service_id: serviceId,
                feature_vector: [
                  normalizedFeatures.cpuNorm,
                  normalizedFeatures.memoryNorm,
                  normalizedFeatures.latencyNorm,
                  normalizedFeatures.errorRate,
                ],
                pod_uptime_sec: uptimeSeconds,
              })
            : {
                service_id: serviceId,
                is_anomaly: Boolean(sigs.isAnomaly),
                anomaly_score: Number(sigs.anomalyScore ?? 0),
                decision_function_score: Number(sigs.decisionFunctionScore ?? 0),
                prefiltered: Boolean(sigs.prefiltered),
                reason:
                  sigs.anomalyReason ||
                  (sigs.prefiltered
                    ? 'Startup noise suppressed by 90s Cao & Long pre-filter'
                    : sigs.isAnomaly
                    ? 'Anomaly detected by Isolation Forest'
                    : 'Within normal operational bounds'),
                status: svcEval.mlInferenceStatus,
                inference_mode: svcEval.mlInferenceMode,
                feature_attributions: sigs.featureAttributions,
              };

        return {
          serviceId,
          hasTelemetry: Boolean(svcEval.hasTelemetry),
          prediction,
          rawMetrics: {
            cpuMillicores,
            memoryMB,
            p95LatencyMs,
            errorCount: Math.round(Number(raw.failedRequests ?? raw.errorCount ?? 0)),
            totalRequests: Math.round(Number(raw.totalRequests ?? 0)),
            lokiErrorLogs: Number(svcEval.diagnostics?.lokiErrorLogs ?? 0),
            uptimeSeconds,
          },
          normalizedFeatures,
          normalizationProfile: profile,
          diagnostics: svcEval.diagnostics,
          evaluatedAt: new Date().toLocaleTimeString(),
        };
      }
    } catch {
      // Fall through to snapshot + /config/normalization
    }

    // 3. Fallback 2: Telemetry Collector snapshot normalized with backend /config/normalization profile
    let cpuMillicores = 0;
    let memoryMB = 0;
    let p95LatencyMs = 0;
    let failedRequests = 0;
    let totalRequests = 0;
    let lokiErrorLogs = 0;
    let httpErrorRate = 0.0;
    let uptimeSeconds = podUptimeOverride ?? 0.0;
    let liveLimits: Partial<NormalizationProfile> = {};

    let snapshotRes: Response | null = null;
    for (const url of [
      `/api/telemetry/snapshot?services=${encodeURIComponent(serviceId)}`,
      `http://localhost:8787/api/telemetry/snapshot?services=${encodeURIComponent(serviceId)}`,
    ]) {
      try {
        const res = await fetch(url);
        if (res.ok) {
          snapshotRes = res;
          break;
        }
      } catch {
        continue;
      }
    }

    if (snapshotRes && snapshotRes.ok) {
      try {
        const snapJson = await snapshotRes.json();
        const s = snapJson?.snapshots?.find((item: any) => item.serviceId === serviceId);
        if (s) {
          const liveCpuLim = Number(s.k8s?.cpuLimitMillicores || s.prometheus?.cpuLimitMillicores || 0);
          const liveMemLim = Number(s.k8s?.memoryLimitMB || s.prometheus?.memoryLimitMB || 0);
          const liveSlo = Number(s.k8s?.latencySloMs || s.prometheus?.latencySloMs || 0);
          liveLimits = {
            ...(liveCpuLim > 0 ? { cpuLimitMillicores: liveCpuLim } : {}),
            ...(liveMemLim > 0 ? { memoryLimitMB: liveMemLim } : {}),
            ...(liveSlo > 0 ? { latencySloMs: liveSlo } : {}),
            ...(liveCpuLim > 0 || liveMemLim > 0 || liveSlo > 0 ? { source: 'live_resource_limit' } : {}),
          };

          cpuMillicores = Number(s.prometheus?.cpuUsageMillicores || 0);
          memoryMB = Number(s.prometheus?.memoryUsageMB || 0);
          p95LatencyMs = Number(s.prometheus?.p95LatencyMs || s.prometheus?.avgResponseTimeMs || 0);
          // Request-based HTTP error rate only (Loki logs kept strictly separate as diagnostics)
          failedRequests = Number(s.prometheus?.failedRequests || 0);
          totalRequests = Number(s.prometheus?.totalRequests || 0);
          lokiErrorLogs = Number(s.loki?.errorCount || 0);
          if (typeof s.prometheus?.requestErrorRate === 'number') {
            httpErrorRate = clamp01(s.prometheus.requestErrorRate);
          } else if (totalRequests > 0) {
            httpErrorRate = clamp01(failedRequests / totalRequests);
          } else {
            httpErrorRate = 0.0;
          }

          if (
            podUptimeOverride === undefined &&
            typeof s.k8s?.uptimeSeconds === 'number' &&
            (s.sources?.kubernetes || s.k8s.uptimeSeconds > 0)
          ) {
            uptimeSeconds = s.k8s.uptimeSeconds;
          }
        }
      } catch {
        // ignore parse errors
      }
    }

    const normalizationProfile = await this.resolveServiceProfile(serviceId, liveLimits);
    const normalizedFeatures = this.normalizeRawWithProfile(
      {
        cpuMillicores,
        memoryMB,
        p95LatencyMs,
        errorRate: httpErrorRate,
        failedRequests,
        totalRequests,
      },
      normalizationProfile
    );

    const prediction = await this.predict({
      service_id: serviceId,
      feature_vector: [
        normalizedFeatures.cpuNorm,
        normalizedFeatures.memoryNorm,
        normalizedFeatures.latencyNorm,
        normalizedFeatures.errorRate,
      ],
      pod_uptime_sec: uptimeSeconds,
    });

    return {
      serviceId,
      prediction,
      rawMetrics: {
        cpuMillicores,
        memoryMB,
        p95LatencyMs,
        errorCount: Math.round(failedRequests),
        totalRequests: Math.round(totalRequests),
        lokiErrorLogs,
        uptimeSeconds,
      },
      normalizedFeatures,
      normalizationProfile,
      diagnostics: { lokiErrorLogs },
      evaluatedAt: new Date().toLocaleTimeString(),
    };
  }
}
