/**
 * Builds and persists Operational Performance (35% OP) Executive & Engineering Reports
 * combining 5-Component P-Score (15%), 3-Component Scalability S-Score (20%),
 * live SLI/SLO/SLA compliance, Apdex v1.1, and real backend recommendations.
 */
export interface MetricThreshold<T = number> {
  sli: T;
  slo: T;
  sla: T;
  unit: string;
  status: 'COMPLIANT' | 'AT_RISK' | 'BREACHED';
}

export interface ErrorBudgetInfo {
  totalBudgetPercent: number;
  remainingBudgetPercent: number;
  consumedBudgetPercent: number;
  burnRate: number;
  budgetStatus: 'HEALTHY' | 'ELEVATED_BURN' | 'EXHAUSTED';
  releaseRecommendation: 'SAFE_TO_DEPLOY' | 'PROCEED_WITH_CANARY' | 'RELEASE_FREEZE';
  explanation: string;
}

export interface SliSloSlaFramework {
  availability: MetricThreshold<number>;
  p95Latency: MetricThreshold<number>;
  p99Latency: MetricThreshold<number>;
  errorRate: MetricThreshold<number>;
  throughputRps: number;
  hasLiveTraffic: boolean;
  errorBudget: ErrorBudgetInfo;
}

export interface ScalabilityProfile {
  sScore: number;
  gateApplied: boolean;
  orchestrator: string;
  hpaConfigured: boolean | null;
  autoscalingCapability: string;
  podReplicaCount: number;
  podSpinUpLagSec: number;
  hpaTriggerEvents: number;
  weights: {
    scalingResponsiveness: number;
    resourceElasticity: number;
    scalingStability: number;
  };
  signals: {
    responsivenessScore: number;
    responsivenessLevel: string;
    elasticityScore: number;
    elasticityLevel: string;
    stabilityScore: number;
    stabilityLevel: string;
  };
  penalties: {
    responsivenessPenaltyPts: number;
    elasticityPenaltyPts: number;
    stabilityPenaltyPts: number;
    totalPenaltyPts: number;
  };
}

export interface RedMetricsProfile {
  rateRps: number;
  errorRatePercent: number;
  avgDurationMs: number;
  p95DurationMs: number;
  p99DurationMs: number;
  tailLatencyRatio: number;
  apdexScore: number;
  apdexRating: string;
  apdexThresholdMs: number;
  apdexMethod: string;
}

export interface TracingBottleneckProfile {
  directFanOutCount: number;
  maxDependencyDepth: number;
  executionPattern: string;
  sequentialRatio: number;
  isApiGateway: boolean;
  attenuationFactor: number;
  rootSpanLatencyMs: number;
  primaryBottleneck: string;
}

export interface PrioritizedAction {
  priority: 'High' | 'Medium' | 'Low';
  ruleId?: string;
  category?: string;
  title: string;
  description: string;
  expectedImpact: string;
  projectedDeltaPts?: number;
}

export interface ScoreHistoryCheckpoint {
  label: string;
  pScore: number;
  sScore?: number;
  opScore?: number;
}

export interface PScoreExecutiveReport {
  id: string;
  serviceId: string;
  hasTelemetry: boolean;
  evaluatedAt: string;
  timestampMs: number;
  overallPScore: number;
  overallSScore: number;
  overallOpScore: number;
  opRubricRollup: {
    performancePts: number;
    performanceMaxPts: number;
    scalabilityPts: number;
    scalabilityMaxPts: number;
    totalOpPts: number;
    maxOpPts: number;
  };
  gateApplied: boolean;
  verdict: {
    statusBadge: 'EXCELLENT' | 'GOOD' | 'WATCH' | 'CRITICAL';
    levelLabel: string;
    headline: string;
    oneSentenceVerdict: string;
    riskAssessment: 'LOW' | 'MODERATE' | 'HIGH';
  };
  maturityTier: {
    level: number;
    tier: string;
    shortLabel: string;
    summary: string;
  };
  cards: {
    speed: {
      value: string;
      context: string;
      techDetail: string;
      status: 'GOOD' | 'WATCH' | 'CRITICAL';
    };
    reliability: {
      value: string;
      context: string;
      techDetail: string;
      status: 'GOOD' | 'WATCH' | 'CRITICAL';
    };
    scalability: {
      value: string;
      context: string;
      techDetail: string;
      status: 'GOOD' | 'WATCH' | 'CRITICAL';
    };
    health: {
      value: string;
      context: string;
      techDetail: string;
      status: 'GOOD' | 'WATCH' | 'CRITICAL';
      percentLeft: number;
    };
  };
  topActions: PrioritizedAction[];
  estimatedTotalGainPts: number;
  weights: {
    drift: number;
    fanout: number;
    throughput: number;
    resource: number;
    anomaly: number;
  };
  signals: {
    driftScore: number;
    fanOutScore: number;
    throughputScore: number;
    resourceScore: number;
    anomalyScore: number;
  };
  penalties: {
    driftPenaltyPts: number;
    fanOutPenaltyPts: number;
    throughputPenaltyPts: number;
    resourcePenaltyPts: number;
    anomalyPenaltyPts: number;
    totalPenaltyPts: number;
  };
  ahpSummary: {
    pConsistencyRatio: number;
    pIsConsistent: boolean;
    pRandomIndex: number;
    sConsistencyRatio: number;
    sIsConsistent: boolean;
    sRandomIndex: number;
  };
  scalability: ScalabilityProfile;
  sliSloSla: SliSloSlaFramework;
  redMetrics: RedMetricsProfile;
  tracing: TracingBottleneckProfile;
  recentHistory: ScoreHistoryCheckpoint[];
}

const REPORT_API_BASE = '/api/telemetry/report';
const FALLBACK_REPORT_API = 'http://localhost:8787/api/telemetry/report';

export class ReportService {
  /**
   * Generates a strictly telemetry-backed 3-Layer Operational Performance Report
   * (5-Component P-Score 15% + 3-Component Scalability S-Score 20% = 35% OP).
   */
  public static buildExecutiveReport(
    evalData: any,
    targetServiceId: string
  ): PScoreExecutiveReport {
    const serviceEval =
      evalData?.serviceEvaluations?.find((s: any) => s.serviceId === targetServiceId) ||
      evalData?.serviceEvaluations?.[0] ||
      {};

    const hasTelemetry = Boolean(serviceEval?.hasTelemetry ?? (evalData?.overallPScore > 0));
    const raw = serviceEval.rawMetrics || {};
    const signals = serviceEval.signals || {};
    const penalties = serviceEval.penalties || {};
    const apdexTail = serviceEval.apdexAndTail || {};
    const scalObj = serviceEval.scalability || {};
    const scalSignals = scalObj.signals || {};
    const scalPenalties = scalObj.penalties || {};
    const normProfile = serviceEval.normalizationProfile || {};

    const pScoreVal = Math.round(Number(serviceEval.pScore ?? evalData?.overallPScore ?? 0) * 10) / 10;
    const sScoreVal = Math.round(Number(serviceEval.sScore ?? evalData?.overallSScore ?? 0) * 10) / 10;
    const perfPts = Number(((pScoreVal / 100) * 15).toFixed(2));
    const scalePts = Number(((sScoreVal / 100) * 20).toFixed(2));
    const totalOpPts = Number((perfPts + scalePts).toFixed(2));
    const opScoreVal =
      typeof serviceEval.opScore === 'number'
        ? Math.round(serviceEval.opScore * 10) / 10
        : Math.round(((totalOpPts / 35) * 100) * 10) / 10;

    // Live per-service latency SLO & metrics
    const latencySloMs = Number(normProfile.latencySloMs || 200);
    const latencySlaMs = Math.round(latencySloMs * 2);
    const p99SloMs = Math.round(latencySloMs * 1.5);
    const p99SlaMs = Math.round(latencySloMs * 3);

    const p95 = parseFloat(Number(raw.p95LatencyMs ?? signals.liveP95LatencyMs ?? 0).toFixed(1));
    const p99 = parseFloat(Number(raw.p99LatencyMs ?? p95).toFixed(1));
    const avg = parseFloat(Number(raw.avgResponseTimeMs ?? 0).toFixed(1));
    const rawRps = parseFloat(Number(raw.rps ?? signals.observedRps ?? 0).toFixed(1));
    const hasLiveTraffic = rawRps > 0;

    // Real HTTP request error rate (from rawMetrics / Apdex v1.1 / FeatureNormalizer / Throughput signal)
    const rawHttpErrRatio =
      typeof raw.httpErrorRate === 'number'
        ? raw.httpErrorRate
        : typeof apdexTail.httpErrorRate === 'number'
        ? apdexTail.httpErrorRate
        : hasLiveTraffic && typeof signals.successfulRps === 'number' && rawRps > 0
        ? Math.max(0, Math.min(1, 1 - signals.successfulRps / rawRps))
        : 0;
    const errorRatePercent = parseFloat((rawHttpErrRatio * 100).toFixed(2));
    const availabilityPercent = hasTelemetry
      ? parseFloat(Math.max(0, 100.0 - errorRatePercent).toFixed(2))
      : 0.0;

    // SLI Compliance Statuses evaluated against per-service SLO/SLA targets
    const availabilityStatus: 'COMPLIANT' | 'AT_RISK' | 'BREACHED' =
      !hasTelemetry
        ? 'BREACHED'
        : availabilityPercent >= 99.9
        ? 'COMPLIANT'
        : availabilityPercent >= 99.0
        ? 'AT_RISK'
        : 'BREACHED';
    const p95Status: 'COMPLIANT' | 'AT_RISK' | 'BREACHED' =
      !hasTelemetry
        ? 'BREACHED'
        : p95 <= latencySloMs
        ? 'COMPLIANT'
        : p95 <= latencySlaMs
        ? 'AT_RISK'
        : 'BREACHED';
    const p99Status: 'COMPLIANT' | 'AT_RISK' | 'BREACHED' =
      !hasTelemetry
        ? 'BREACHED'
        : p99 <= p99SloMs
        ? 'COMPLIANT'
        : p99 <= p99SlaMs
        ? 'AT_RISK'
        : 'BREACHED';
    const errorStatus: 'COMPLIANT' | 'AT_RISK' | 'BREACHED' =
      !hasTelemetry
        ? 'BREACHED'
        : errorRatePercent <= 0.1
        ? 'COMPLIANT'
        : errorRatePercent <= 0.5
        ? 'AT_RISK'
        : 'BREACHED';

    const allCompliant =
      availabilityStatus === 'COMPLIANT' &&
      p95Status === 'COMPLIANT' &&
      p99Status === 'COMPLIANT' &&
      errorStatus === 'COMPLIANT';

    // Error Budget (99.9% SLO -> 0.1% permissible failure budget + latency drift burn pressure)
    const driftPenaltyVal = Number(signals.driftScore ?? 0);
    const totalBudget = 0.1;
    const errorConsumptionPct = (errorRatePercent / totalBudget) * 100;
    const driftConsumptionPct = driftPenaltyVal * 60;
    const consumedBudget = hasTelemetry
      ? Math.min(100, Math.max(0, parseFloat(Math.max(errorConsumptionPct, driftConsumptionPct).toFixed(1))))
      : 100;
    const remainingBudget = parseFloat(Math.max(0, 100.0 - consumedBudget).toFixed(1));
    const burnRate = hasTelemetry
      ? parseFloat(
          Math.max(
            0.5,
            errorRatePercent > 0
              ? errorRatePercent / (totalBudget * 0.25)
              : 1.0 + driftPenaltyVal * 5.0
          ).toFixed(2)
        )
      : 0;

    const budgetStatus: 'HEALTHY' | 'ELEVATED_BURN' | 'EXHAUSTED' =
      !hasTelemetry || remainingBudget <= 10
        ? 'EXHAUSTED'
        : remainingBudget > 40 && burnRate < 2.0
        ? 'HEALTHY'
        : 'ELEVATED_BURN';

    const releaseRecommendation: 'SAFE_TO_DEPLOY' | 'PROCEED_WITH_CANARY' | 'RELEASE_FREEZE' =
      !hasTelemetry || pScoreVal < 50 || remainingBudget <= 20 || availabilityStatus === 'BREACHED'
        ? 'RELEASE_FREEZE'
        : remainingBudget > 50 && p95Status === 'COMPLIANT' && pScoreVal >= 70
        ? 'SAFE_TO_DEPLOY'
        : 'PROCEED_WITH_CANARY';

    // Verdict derived strictly from live scores & compliance
    let statusBadge: 'EXCELLENT' | 'GOOD' | 'WATCH' | 'CRITICAL' = 'GOOD';
    let levelLabel = 'Level 3 · Resilient & Tuned';
    let headline = '';
    let oneSentenceVerdict = '';
    let riskAssessment: 'LOW' | 'MODERATE' | 'HIGH' = 'LOW';

    if (!hasTelemetry) {
      statusBadge = 'CRITICAL';
      levelLabel = 'Offline · No Active Telemetry';
      riskAssessment = 'HIGH';
      headline = 'No Live Telemetry Available';
      oneSentenceVerdict =
        'No active Prometheus, Jaeger, or container metrics were observed for this service.';
    } else if (opScoreVal >= 85 && allCompliant) {
      statusBadge = 'EXCELLENT';
      levelLabel = 'Level 4 · Optimized (Proactive)';
      riskAssessment = 'LOW';
      headline = 'Peak Operational Performance & Scalability';
      oneSentenceVerdict =
        'Service meets latency, error-rate, and autoscaling targets across both P-Score (15%) and S-Score (20%).';
    } else if (opScoreVal >= 70 && allCompliant) {
      statusBadge = 'GOOD';
      levelLabel = 'Level 3 · Resilient & Tuned';
      riskAssessment = 'LOW';
      headline = 'Production-Ready: Stable Performance & Scaling';
      oneSentenceVerdict =
        'Service satisfies SLA/SLO contracts with moderate optimization headroom in fan-out or elasticity.';
    } else if (opScoreVal >= 50) {
      statusBadge = 'WATCH';
      levelLabel = 'Level 2 · Developing (Reactive)';
      riskAssessment = 'MODERATE';
      headline = 'Attention Required: Latency Drift or Static Scaling Gap';
      oneSentenceVerdict =
        'Performance penalties or missing horizontal autoscaling (HPA) hold combined OP maturity in Developing tier.';
    } else {
      statusBadge = 'CRITICAL';
      levelLabel = 'Level 1 · Foundational (High Risk)';
      riskAssessment = 'HIGH';
      headline = 'Critical Operational Degradation: Release Freeze Advised';
      oneSentenceVerdict =
        'Severe latency regression, active ML anomaly, or scaling failure triggered a critical-component gate.';
    }

    // 4 Layer-2 Executive Cards
    const speedStatus: 'GOOD' | 'WATCH' | 'CRITICAL' =
      p95Status === 'COMPLIANT' ? 'GOOD' : p95Status === 'AT_RISK' ? 'WATCH' : 'CRITICAL';
    const reliabilityStatus: 'GOOD' | 'WATCH' | 'CRITICAL' =
      availabilityStatus === 'COMPLIANT' ? 'GOOD' : availabilityStatus === 'AT_RISK' ? 'WATCH' : 'CRITICAL';
    const scalabilityStatus: 'GOOD' | 'WATCH' | 'CRITICAL' =
      !hasTelemetry || sScoreVal < 50 ? 'CRITICAL' : sScoreVal >= 70 ? 'GOOD' : 'WATCH';
    const healthStatus: 'GOOD' | 'WATCH' | 'CRITICAL' =
      !hasTelemetry || remainingBudget < 20 ? 'CRITICAL' : remainingBudget >= 50 ? 'GOOD' : 'WATCH';

    // Real recommendations from backend engine (service-scoped first, then cluster)
    const rawRecs: any[] = Array.isArray(evalData?.recommendations) ? evalData.recommendations : [];
    const matchingRecs = rawRecs.filter((r) => r.serviceId === targetServiceId);
    const selectedRecs = (matchingRecs.length > 0 ? matchingRecs : rawRecs).slice(0, 3);

    const topActions: PrioritizedAction[] =
      selectedRecs.length > 0
        ? selectedRecs.map((rec) => ({
            priority: rec.impact === 'HIGH' ? 'High' : rec.impact === 'LOW' ? 'Low' : 'Medium',
            ruleId: rec.ruleId,
            category: rec.category,
            title: rec.title,
            description: rec.description,
            expectedImpact:
              rec.expectedSScoreImprovement ||
              rec.expectedPScoreImprovement ||
              (rec.projectedServiceDeltaPts ? `+${rec.projectedServiceDeltaPts} pts` : 'Improves OP score'),
            projectedDeltaPts:
              typeof rec.projectedServiceDeltaPts === 'number' ? rec.projectedServiceDeltaPts : undefined,
          }))
        : [
            {
              priority: 'Low',
              title: hasTelemetry
                ? 'Maintain Automated Regression Monitoring'
                : 'Restore Service Telemetry Collection',
              description: hasTelemetry
                ? 'All five performance sub-components and three scalability signals are currently below remediation thresholds.'
                : 'Verify container health and Prometheus/Docker scraping on Telemetry Collector (:8787).',
              expectedImpact: hasTelemetry ? 'Sustains current maturity tier' : 'Enables live OP scoring',
              projectedDeltaPts: 0,
            },
          ];

    const estimatedTotalGainPts = parseFloat(
      topActions
        .reduce((acc, a) => acc + (typeof a.projectedDeltaPts === 'number' ? a.projectedDeltaPts : 0), 0)
        .toFixed(1)
    );

    // Real weights & AHP metadata (5-component P-Score + 3-component S-Score)
    const pWeights = {
      drift: Number(evalData?.weights?.drift ?? 4 / 15),
      fanout: Number(evalData?.weights?.fanout ?? 3 / 15),
      throughput: Number(evalData?.weights?.throughput ?? 3 / 15),
      resource: Number(evalData?.weights?.resource ?? 2 / 15),
      anomaly: Number(evalData?.weights?.anomaly ?? 3 / 15),
    };
    const sWeights = {
      scalingResponsiveness: Number(
        scalObj?.weights?.scalingResponsiveness ?? evalData?.scalabilityWeights?.scalingResponsiveness ?? 0.35
      ),
      resourceElasticity: Number(
        scalObj?.weights?.resourceElasticity ?? evalData?.scalabilityWeights?.resourceElasticity ?? 0.30
      ),
      scalingStability: Number(
        scalObj?.weights?.scalingStability ?? evalData?.scalabilityWeights?.scalingStability ?? 0.35
      ),
    };

    const pAhp = evalData?.ahpValidation || {};
    const sAhp = evalData?.scalabilityAhpValidation || {};

    const respPen = Number(signals.scalingResponsivenessScore ?? scalSignals.scalingResponsivenessScore ?? 0);
    const elasPen = Number(signals.resourceElasticityScore ?? scalSignals.resourceElasticityScore ?? 0);
    const stabPen = Number(signals.scalingStabilityScore ?? scalSignals.scalingStabilityScore ?? 0);

    const hpaConfigured =
      typeof raw.hpaConfigured === 'boolean'
        ? raw.hpaConfigured
        : typeof signals.hpaConfigured === 'boolean'
        ? signals.hpaConfigured
        : null;
    const autoscalingCap = String(
      signals.autoscalingCapability || scalObj.autoscalingCapability || 'UNSPECIFIED'
    );
    const replicas = Number(raw.podReplicaCount ?? scalSignals.podReplicaCount ?? 0);
    const spinUpLag = Number(raw.podSpinUpLagSec ?? scalSignals.podSpinUpLagSec ?? 0);
    const hpaEvents = Number(raw.hpaTriggerEvents ?? scalSignals.hpaTriggerEvents ?? 0);

    // Real history checkpoints from backend pScoreHistory (no fake Run 1..4 array)
    const rawHistory: any[] = Array.isArray(evalData?.pScoreHistory) ? evalData.pScoreHistory : [];
    const recentHistory: ScoreHistoryCheckpoint[] = rawHistory.slice(-5).map((pt, idx) => ({
      label: pt.timeSlot || `Run ${idx + 1}`,
      pScore: Math.round(Number(pt.overallPScore ?? 0) * 10) / 10,
      sScore: pt.overallSScore != null ? Math.round(Number(pt.overallSScore) * 10) / 10 : undefined,
      opScore: pt.overallOpScore != null ? Math.round(Number(pt.overallOpScore) * 10) / 10 : undefined,
    }));

    const apdexScore = typeof apdexTail.apdexScore === 'number' ? apdexTail.apdexScore : 0;
    const apdexThresholdMs = Number(apdexTail.apdexThresholdMs ?? Math.round(latencySloMs * 0.5));
    const apdexRating = String(apdexTail.apdexRating || (hasTelemetry ? 'POOR' : 'NO_DATA'));

    return {
      id: `OPR-${Date.now().toString(36).toUpperCase()}-${Math.floor(Math.random() * 1000)}`,
      serviceId: targetServiceId || 'cluster-wide',
      hasTelemetry,
      evaluatedAt: new Date().toISOString().replace('T', ' ').slice(0, 19),
      timestampMs: Date.now(),
      overallPScore: pScoreVal,
      overallSScore: sScoreVal,
      overallOpScore: opScoreVal,
      opRubricRollup: {
        performancePts: Number(serviceEval?.opRubricRollup?.performancePts ?? perfPts),
        performanceMaxPts: 15,
        scalabilityPts: Number(serviceEval?.opRubricRollup?.scalabilityPts ?? scalePts),
        scalabilityMaxPts: 20,
        totalOpPts: Number(serviceEval?.opRubricRollup?.totalOpPts ?? totalOpPts),
        maxOpPts: 35,
      },
      gateApplied: Boolean(serviceEval.gateApplied || serviceEval.scalabilityGateApplied),
      verdict: {
        statusBadge,
        levelLabel,
        headline,
        oneSentenceVerdict,
        riskAssessment,
      },
      maturityTier: serviceEval.maturityTier || {
        level: opScoreVal >= 85 ? 4 : opScoreVal >= 70 ? 3 : opScoreVal >= 50 ? 2 : 1,
        tier: levelLabel,
        shortLabel: levelLabel.split('·')[0].trim(),
        summary: oneSentenceVerdict,
      },
      cards: {
        speed: {
          value: hasTelemetry ? `${p95} ms` : '--',
          context: hasTelemetry
            ? `SLO: ≤ ${latencySloMs} ms ${p95Status === 'COMPLIANT' ? '✓' : '⚠'}`
            : 'No latency telemetry',
          techDetail: hasTelemetry
            ? `Avg: ${avg}ms · P99: ${p99}ms · Apdex: ${apdexScore.toFixed(2)}`
            : 'Awaiting live scrape',
          status: speedStatus,
        },
        reliability: {
          value: hasTelemetry ? `${availabilityPercent}%` : '--',
          context: hasTelemetry
            ? `SLO: ≥ 99.9% ${availabilityStatus === 'COMPLIANT' ? '✓' : '⚠'}`
            : 'No request telemetry',
          techDetail: hasTelemetry
            ? `HTTP Error Rate: ${errorRatePercent}% · ${rawRps} RPS`
            : 'Service offline',
          status: reliabilityStatus,
        },
        scalability: {
          value: hasTelemetry ? `${sScoreVal.toFixed(1)}/100` : '--',
          context:
            hpaConfigured === true
              ? `HPA Active · ${replicas} replica(s)`
              : hpaConfigured === false
              ? `Static (${replicas} replica, No HPA)`
              : `${replicas} replica(s)`,
          techDetail: `Lag: ${spinUpLag}s · HPA Events: ${hpaEvents} · ${autoscalingCap.replace(/_/g, ' ')}`,
          status: scalabilityStatus,
        },
        health: {
          value: hasTelemetry ? `${remainingBudget}% left` : '--',
          context: hasTelemetry ? `Burn rate: ${burnRate}x` : 'No active telemetry',
          techDetail: `Gate: ${releaseRecommendation.replace(/_/g, ' ')}`,
          status: healthStatus,
          percentLeft: remainingBudget,
        },
      },
      topActions,
      estimatedTotalGainPts,
      weights: pWeights,
      signals: {
        driftScore: Number(signals.driftScore ?? 0),
        fanOutScore: Number(signals.fanOutScore ?? 0),
        throughputScore: Number(signals.throughputScore ?? 0),
        resourceScore: Number(signals.resourceScore ?? 0),
        anomalyScore: Number(signals.anomalyScore ?? 0),
      },
      penalties: {
        driftPenaltyPts: Number(penalties.driftPenaltyPts ?? 0),
        fanOutPenaltyPts: Number(penalties.fanOutPenaltyPts ?? 0),
        throughputPenaltyPts: Number(penalties.throughputPenaltyPts ?? 0),
        resourcePenaltyPts: Number(penalties.resourcePenaltyPts ?? 0),
        anomalyPenaltyPts: Number(penalties.anomalyPenaltyPts ?? 0),
        totalPenaltyPts: Number(penalties.totalPenaltyPts ?? 0),
      },
      ahpSummary: {
        pConsistencyRatio: Number(pAhp.consistencyRatioCR ?? pAhp.consistencyRatio ?? 0),
        pIsConsistent: Boolean(pAhp.isConsistent ?? true),
        pRandomIndex: Number(pAhp.randomIndexRI ?? pAhp.randomIndex ?? 1.12),
        sConsistencyRatio: Number(sAhp.consistencyRatioCR ?? sAhp.consistencyRatio ?? 0),
        sIsConsistent: Boolean(sAhp.isConsistent ?? true),
        sRandomIndex: Number(sAhp.randomIndexRI ?? sAhp.randomIndex ?? 0.58),
      },
      scalability: {
        sScore: sScoreVal,
        gateApplied: Boolean(serviceEval.scalabilityGateApplied ?? scalObj.gateApplied),
        orchestrator: String(raw.orchestrator || signals.orchestrator || scalObj.orchestrator || 'unknown'),
        hpaConfigured,
        autoscalingCapability: autoscalingCap,
        podReplicaCount: replicas,
        podSpinUpLagSec: spinUpLag,
        hpaTriggerEvents: hpaEvents,
        weights: sWeights,
        signals: {
          responsivenessScore: respPen,
          responsivenessLevel: String(signals.scalingResponsivenessLevel ?? scalSignals.scalingResponsivenessLevel ?? 'NO_DATA'),
          elasticityScore: elasPen,
          elasticityLevel: String(signals.resourceElasticityLevel ?? scalSignals.resourceElasticityLevel ?? 'NO_DATA'),
          stabilityScore: stabPen,
          stabilityLevel: String(signals.scalingStabilityLevel ?? scalSignals.scalingStabilityLevel ?? 'NO_DATA'),
        },
        penalties: {
          responsivenessPenaltyPts: Number(
            scalPenalties.scalingResponsivenessPenaltyPts ?? Number((respPen * sWeights.scalingResponsiveness * 100).toFixed(2))
          ),
          elasticityPenaltyPts: Number(
            scalPenalties.resourceElasticityPenaltyPts ?? Number((elasPen * sWeights.resourceElasticity * 100).toFixed(2))
          ),
          stabilityPenaltyPts: Number(
            scalPenalties.scalingStabilityPenaltyPts ?? Number((stabPen * sWeights.scalingStability * 100).toFixed(2))
          ),
          totalPenaltyPts: Number(
            scalPenalties.totalPenaltyPts ??
              Number(
                ((respPen * sWeights.scalingResponsiveness + elasPen * sWeights.resourceElasticity + stabPen * sWeights.scalingStability) * 100).toFixed(2)
              )
          ),
        },
      },
      sliSloSla: {
        availability: {
          sli: availabilityPercent,
          slo: 99.9,
          sla: 99.0,
          unit: '%',
          status: availabilityStatus,
        },
        p95Latency: {
          sli: p95,
          slo: latencySloMs,
          sla: latencySlaMs,
          unit: 'ms',
          status: p95Status,
        },
        p99Latency: {
          sli: p99,
          slo: p99SloMs,
          sla: p99SlaMs,
          unit: 'ms',
          status: p99Status,
        },
        errorRate: {
          sli: errorRatePercent,
          slo: 0.1,
          sla: 0.5,
          unit: '%',
          status: errorStatus,
        },
        throughputRps: rawRps,
        hasLiveTraffic,
        errorBudget: {
          totalBudgetPercent: totalBudget,
          remainingBudgetPercent: remainingBudget,
          consumedBudgetPercent: consumedBudget,
          burnRate,
          budgetStatus,
          releaseRecommendation,
          explanation:
            releaseRecommendation === 'SAFE_TO_DEPLOY'
              ? `Safety margin is healthy (${remainingBudget}% left, burn rate ${burnRate}x). Standard releases approved.`
              : releaseRecommendation === 'PROCEED_WITH_CANARY'
              ? `Elevated burn or developing tier (${remainingBudget}% left, burn rate ${burnRate}x). Canary deployment recommended.`
              : `Critical gate or budget pressure (${remainingBudget}% left). Release freeze advised until remediation lands.`,
        },
      },
      redMetrics: {
        rateRps: rawRps,
        errorRatePercent,
        avgDurationMs: avg,
        p95DurationMs: p95,
        p99DurationMs: p99,
        tailLatencyRatio: Number(apdexTail.tailLatencyRatio ?? (p95 > 0 ? parseFloat((p99 / p95).toFixed(2)) : 1.0)),
        apdexScore,
        apdexRating,
        apdexThresholdMs,
        apdexMethod: String(apdexTail.apdexMethod || 'no_data'),
      },
      tracing: {
        directFanOutCount: Number(signals.directFanOutCount ?? 0),
        maxDependencyDepth: Number(signals.maxDependencyDepth ?? 1),
        executionPattern: String(signals.executionPattern || 'SINGLE'),
        sequentialRatio: Number(signals.sequentialRatio ?? 0),
        isApiGateway: Boolean(signals.isApiGateway),
        attenuationFactor: Number(signals.attenuationFactor ?? 1.0),
        rootSpanLatencyMs: Number(signals.liveP95LatencyMs ?? p95),
        primaryBottleneck: signals.isApiGateway
          ? 'Edge Ingress Routing (0.3x Attenuated)'
          : Number(signals.directFanOutCount ?? 0) === 0
          ? 'Standalone Service (No Downstream Fan-Out)'
          : signals.executionPattern === 'SEQUENTIAL_N_PLUS_1'
          ? 'Sequential N+1 Downstream Chain'
          : 'Downstream Synchronous Dependency',
      },
      recentHistory,
    };
  }

  /**
   * Persists report to MongoDB.
   */
  public static async saveReport(report: PScoreExecutiveReport): Promise<{ success: boolean; id?: string }> {
    try {
      const res = await fetch(`${REPORT_API_BASE}/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(report),
      });
      if (res.ok) return await res.json();
    } catch {
      try {
        const res = await fetch(`${FALLBACK_REPORT_API}/save`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(report),
        });
        if (res.ok) return await res.json();
      } catch (err) {
        console.warn('Could not save to MongoDB:', err);
      }
    }
    return { success: false };
  }

  /**
   * Fetches historical reports from MongoDB.
   */
  public static async getHistory(serviceId?: string): Promise<PScoreExecutiveReport[]> {
    const query = serviceId ? `?service=${encodeURIComponent(serviceId)}` : '';
    try {
      const res = await fetch(`${REPORT_API_BASE}/history${query}`);
      if (res.ok) {
        const data = await res.json();
        return data.history || [];
      }
    } catch {
      try {
        const res = await fetch(`${FALLBACK_REPORT_API}/history${query}`);
        if (res.ok) {
          const data = await res.json();
          return data.history || [];
        }
      } catch {
        return [];
      }
    }
    return [];
  }
}
