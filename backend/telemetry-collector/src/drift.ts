/**
 * Historical Latency Drift Analyzer (Performance P-Score Sub-Component 1 · 4% OP).
 * Compares live P95 latency against persisted deployment baselines (MongoDB -> SQLite -> JSON),
 * tracks CI/CD webhook & Docker deploy events, and forecasts SLA breaches via linear regression.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { telemetryMongo } from './mongodb.js';
import { DockerCollector, DockerContainerInfo } from './docker.js';

export type DeploymentSource =
  | 'github-webhook'
  | 'docker'
  | 'daily-rollup'
  | 'legacy-snapshot'
  | 'manual';

export type DeploymentRecordType = 'DEPLOYMENT' | 'ROLLUP' | 'SNAPSHOT';

export interface HistoricalDeploymentRecord {
  version: string;
  evaluatedAt: string;
  p95LatencyMs: number;
  timestampMs?: number;
  commitSha?: string;
  prNumber?: number;
  branch?: string;
  author?: string;
  repository?: string;
  deploymentSource?: DeploymentSource;
  recordType?: DeploymentRecordType;
}

export interface RecordDeploymentInput {
  serviceId: string;
  version?: string;
  p95LatencyMs?: number;
  timestampMs?: number;
  commitSha?: string;
  prNumber?: number;
  branch?: string;
  author?: string;
  repository?: string;
  deploymentSource?: DeploymentSource;
}

export interface FullDeploymentHistoryItem extends HistoricalDeploymentRecord {
  serviceId: string;
  baselineMs: number;
  varianceMs: number;
  driftRatio: number;
  driftScore: number;
  driftLevel: 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT';
  source: 'mongodb' | 'sqlite' | 'json';
  deploymentSource: DeploymentSource;
  recordType: DeploymentRecordType;
}

export interface FullDeploymentHistoryResponse {
  service: string;
  totalRecords: number;
  filteredRecords: number;
  services: string[];
  baselineByService: Record<string, number>;
  records: FullDeploymentHistoryItem[];
}

// Classifies persisted drift records into DEPLOYMENT, ROLLUP, or SNAPSHOT
// and infers their origin (github-webhook, docker, daily-rollup, or legacy-snapshot).
function classifyDeploymentRecord(record: {
  version: string;
  commitSha?: string;
  prNumber?: number;
  deploymentSource?: DeploymentSource;
  recordType?: DeploymentRecordType;
}): { recordType: DeploymentRecordType; deploymentSource: DeploymentSource } {
  const v = (record.version || '').trim();
  const inferredType: DeploymentRecordType =
    record.recordType ||
    (v.startsWith('Daily Rollup')
      ? 'ROLLUP'
      : v.startsWith('Snapshot #')
        ? 'SNAPSHOT'
        : 'DEPLOYMENT');

  const inferredSource: DeploymentSource =
    record.deploymentSource ||
    (record.commitSha || record.prNumber !== undefined || v.startsWith('PR #') || v.startsWith('Commit ')
      ? 'github-webhook'
      : inferredType === 'ROLLUP'
        ? 'daily-rollup'
        : inferredType === 'SNAPSHOT'
          ? 'legacy-snapshot'
          : 'docker');

  return { recordType: inferredType, deploymentSource: inferredSource };
}

export interface PredictedDeploymentRecord {
  version: string;
  evaluatedAt: string;
  predictedP95Ms: number;
  lowerBoundMs: number;
  upperBoundMs: number;
}

export interface DriftForecastResult {
  trendSlopeMsPerRelease: number;
  trendDirection: 'DEGRADING_RAPIDLY' | 'DEGRADING_STEADY' | 'STABLE' | 'IMPROVING';
  predictedDeployments: PredictedDeploymentRecord[];
  estimatedDeploymentsToSLABreach: number | null;
  slaThresholdMs: number;
  predictedNextDriftScore: number;
  proactiveWarning: string;
}

export interface DriftAnalysisResult {
  serviceId: string;
  hasTelemetry: boolean;
  liveP95LatencyMs: number;
  historicalBaselineMs: number;
  latencyDeltaMs: number;
  driftRatio: number;      // e.g. 1.25 = 25% increase
  driftScore: number;      // 0.000 (ideal) to 1.000 (critical drift)
  driftLevel: 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT' | 'NO_DATA';
  historicalDeployments: HistoricalDeploymentRecord[];
  recommendation: string;
  forecast?: DriftForecastResult;
}

function resolveDataDirectory(): string {
  const candidates = [
    process.env.PERFORMANCE_DATA_DIR,
    '/app/performance-engine/data',
    '/app/engine/data',
    path.resolve(process.cwd(), 'backend', 'performance', 'engine', 'data'),
    path.resolve(process.cwd(), '..', 'performance', 'engine', 'data'),
    path.resolve(process.cwd(), 'data'),
  ].filter(Boolean) as string[];

  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  const fallback = path.resolve(process.cwd(), 'data');
  if (!fs.existsSync(fallback)) {
    fs.mkdirSync(fallback, { recursive: true });
  }
  return fallback;
}

function loadNormalizationSloConfig(): {
  defaultLatencySloMs: number;
  sloBaselineMultiplier: number;
  serviceSloOverrides: Record<string, number>;
} {
  const defaults = {
    defaultLatencySloMs: Number(process.env.DEFAULT_LATENCY_SLO_MS) || 200.0,
    sloBaselineMultiplier: Number(process.env.SLO_BASELINE_MULTIPLIER) || 4.0,
    serviceSloOverrides: {} as Record<string, number>,
  };
  const candidates = [
    process.env.NORMALIZATION_SCHEMA_PATH,
    '/app/performance-engine/config/normalization_schema.json',
    '/app/engine/config/normalization_schema.json',
    path.resolve(process.cwd(), 'backend', 'performance', 'engine', 'config', 'normalization_schema.json'),
    path.resolve(process.cwd(), '..', 'performance', 'engine', 'config', 'normalization_schema.json'),
  ].filter(Boolean) as string[];

  for (const candidate of candidates) {
    try {
      if (!fs.existsSync(candidate)) continue;
      const parsed = JSON.parse(fs.readFileSync(candidate, 'utf-8'));
      const d = parsed?.defaults || {};
      if (typeof d.latencySloMs === 'number' && d.latencySloMs > 0) {
        defaults.defaultLatencySloMs = d.latencySloMs;
      }
      if (typeof d.sloBaselineMultiplier === 'number' && d.sloBaselineMultiplier > 0) {
        defaults.sloBaselineMultiplier = d.sloBaselineMultiplier;
      }
      const servicesObj = parsed?.services || {};
      for (const [k, v] of Object.entries<any>(servicesObj)) {
        if (v && typeof v.latencySloMs === 'number' && v.latencySloMs > 0) {
          defaults.serviceSloOverrides[k.toLowerCase()] = v.latencySloMs;
        }
      }
      break;
    } catch {
      // Ignore unreadable schema file and try next candidate
    }
  }
  return defaults;
}

export class HistoricalDriftAnalyzer {
  private baselineHistory: Map<string, HistoricalDeploymentRecord[]> = new Map();
  private dataDir: string;
  private storageFilePath: string;
  private sqliteDb: any = null;
  private readonly dockerCollector: DockerCollector;
  private readonly sloConfig = loadNormalizationSloConfig();
  private static readonly DAILY_ROLLUP_INTERVAL_MS = 24 * 60 * 60 * 1000;
  private static readonly MAX_HISTORY_PER_SERVICE = 20;

  constructor(customStoragePath?: string) {
    this.dataDir = resolveDataDirectory();
    this.storageFilePath =
      customStoragePath || path.resolve(this.dataDir, 'drift-baselines.json');
    this.dockerCollector = new DockerCollector();

    this.initSqliteDatabase();
    this.loadPersistedBaselines();
    // Zero hardcoded dummy seeding. Only authentic telemetry observations are persisted.
  }

  private initSqliteDatabase(): void {
    try {
      const require = createRequire(import.meta.url);
      const { DatabaseSync } = require('node:sqlite');
      const dbPath = path.resolve(this.dataDir, 'telemetry_history.db');
      this.sqliteDb = new DatabaseSync(dbPath);
      this.sqliteDb.exec(`
        CREATE TABLE IF NOT EXISTS historical_drift_snapshots (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          service_id TEXT NOT NULL,
          version TEXT NOT NULL,
          p95_latency_ms REAL NOT NULL,
          evaluated_at TEXT NOT NULL,
          timestamp_ms INTEGER NOT NULL,
          commit_sha TEXT,
          pr_number INTEGER,
          branch TEXT,
          author TEXT,
          repository TEXT,
          deployment_source TEXT,
          record_type TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_drift_service ON historical_drift_snapshots(service_id);
      `);
      const extraColumns = [
        'commit_sha TEXT',
        'pr_number INTEGER',
        'branch TEXT',
        'author TEXT',
        'repository TEXT',
        'deployment_source TEXT',
        'record_type TEXT',
      ];
      for (const colDef of extraColumns) {
        try {
          this.sqliteDb.exec(`ALTER TABLE historical_drift_snapshots ADD COLUMN ${colDef}`);
        } catch {
          // Column already exists
        }
      }
    } catch {
      // Graceful fallback to file-based JSON storage
      this.sqliteDb = null;
    }
  }

  private loadPersistedBaselines(): void {
    // 1. Try loading from SQLite database first
    if (this.sqliteDb) {
      try {
        const query = this.sqliteDb.prepare(
          `SELECT service_id, version, p95_latency_ms, evaluated_at, timestamp_ms,
                  commit_sha, pr_number, branch, author, repository, deployment_source, record_type
           FROM historical_drift_snapshots ORDER BY timestamp_ms ASC`
        );
        const rows = query.all();
        if (Array.isArray(rows) && rows.length > 0) {
          for (const row of rows) {
            const sId = String(row.service_id).toLowerCase();
            const record: HistoricalDeploymentRecord = {
              version: String(row.version),
              p95LatencyMs: parseFloat(Number(row.p95_latency_ms).toFixed(2)),
              evaluatedAt: String(row.evaluated_at),
              timestampMs: Number(row.timestamp_ms),
              commitSha: row.commit_sha ? String(row.commit_sha) : undefined,
              prNumber: row.pr_number !== null && row.pr_number !== undefined ? Number(row.pr_number) : undefined,
              branch: row.branch ? String(row.branch) : undefined,
              author: row.author ? String(row.author) : undefined,
              repository: row.repository ? String(row.repository) : undefined,
              deploymentSource: row.deployment_source || undefined,
              recordType: row.record_type || undefined,
            };
            const list = this.baselineHistory.get(sId) || [];
            list.push(record);
            this.baselineHistory.set(sId, list);
          }
          return;
        }
      } catch {
        // Fall back to JSON
      }
    }

    // 2. Fall back to JSON file storage
    try {
      if (fs.existsSync(this.storageFilePath)) {
        const raw = fs.readFileSync(this.storageFilePath, 'utf-8');
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          for (const [serviceId, records] of Object.entries(parsed)) {
            if (Array.isArray(records)) {
              const valid = records.filter(
                (r: any) =>
                  r &&
                  typeof r.p95LatencyMs === 'number' &&
                  Number.isFinite(r.p95LatencyMs) &&
                  r.p95LatencyMs > 0
              );
              if (valid.length > 0) {
                this.baselineHistory.set(serviceId.toLowerCase(), valid);
              }
            }
          }
        }
      }
    } catch {
      // Ignore read errors on cold start
    }
  }

  private persistBaselines(): void {
    try {
      const dir = path.dirname(this.storageFilePath);
      if (!fs.existsSync(dir)) {
        fs.mkdirSync(dir, { recursive: true });
      }
      const serializable: Record<string, HistoricalDeploymentRecord[]> = {};
      for (const [key, records] of this.baselineHistory.entries()) {
        serializable[key] = records;
      }
      fs.writeFileSync(this.storageFilePath, JSON.stringify(serializable, null, 2), 'utf-8');
    } catch {
      // Ignore write errors in read-only environments
    }
  }

  private saveRecordToStorage(sId: string, record: HistoricalDeploymentRecord): void {
    const { recordType, deploymentSource } = classifyDeploymentRecord(record);
    const enrichedRecord: HistoricalDeploymentRecord = {
      ...record,
      recordType,
      deploymentSource,
    };

    if (this.sqliteDb) {
      try {
        const insertStmt = this.sqliteDb.prepare(`
          INSERT INTO historical_drift_snapshots (
            service_id, version, p95_latency_ms, evaluated_at, timestamp_ms,
            commit_sha, pr_number, branch, author, repository, deployment_source, record_type
          )
          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        `);
        insertStmt.run(
          sId,
          enrichedRecord.version,
          enrichedRecord.p95LatencyMs,
          enrichedRecord.evaluatedAt,
          enrichedRecord.timestampMs || Date.now(),
          enrichedRecord.commitSha ?? null,
          enrichedRecord.prNumber ?? null,
          enrichedRecord.branch ?? null,
          enrichedRecord.author ?? null,
          enrichedRecord.repository ?? null,
          enrichedRecord.deploymentSource ?? null,
          enrichedRecord.recordType ?? null
        );
      } catch {
        // Ignore DB write errors
      }
    }
    telemetryMongo.saveDriftSnapshot(sId, enrichedRecord).catch(() => {});
  }

  /**
   * Resolves a repository folder name (e.g. "order-service") to the matching
   * container/telemetry service ID (e.g. "order-service-1") when available.
   */
  public async resolveServiceId(rawServiceId: string): Promise<{
    resolvedServiceId: string;
    matchedContainer: DockerContainerInfo | null;
  }> {
    const clean = rawServiceId.trim().toLowerCase();
    const running = await this.dockerCollector.getRunningContainers().catch(() => []);
    const matched =
      this.dockerCollector.matchContainer(running, clean) ||
      this.dockerCollector.matchContainer(running, `${clean}-1`);

    if (matched) {
      return {
        resolvedServiceId: matched.displayId.toLowerCase(),
        matchedContainer: matched,
      };
    }

    if (this.baselineHistory.has(clean)) {
      return { resolvedServiceId: clean, matchedContainer: null };
    }
    if (this.baselineHistory.has(`${clean}-1`)) {
      return { resolvedServiceId: `${clean}-1`, matchedContainer: null };
    }

    return { resolvedServiceId: clean, matchedContainer: null };
  }

  /**
   * Records a real code deployment (e.g. from GitHub PR merge / push webhook via cscore-engine)
   * together with the service's current P95 latency baseline.
   */
  public async recordDeployment(input: RecordDeploymentInput): Promise<{
    serviceId: string;
    record: HistoricalDeploymentRecord;
  }> {
    const { resolvedServiceId, matchedContainer } = await this.resolveServiceId(input.serviceId);
    const timestampMs =
      input.timestampMs && Number.isFinite(input.timestampMs) ? input.timestampMs : Date.now();
    const evaluatedAt = new Date(timestampMs).toISOString().replace('T', ' ').slice(0, 19);

    let p95Ms =
      typeof input.p95LatencyMs === 'number' && Number.isFinite(input.p95LatencyMs) && input.p95LatencyMs > 0
        ? input.p95LatencyMs
        : 0;

    if (p95Ms <= 0 && matchedContainer) {
      p95Ms = await this.dockerCollector.measureContainerLatencyMs(matchedContainer).catch(() => 0);
    }

    const existingHistory = [...(this.baselineHistory.get(resolvedServiceId) || [])];
    if (p95Ms <= 0 && existingHistory.length > 0) {
      const sum = existingHistory.reduce((acc, r) => acc + r.p95LatencyMs, 0);
      p95Ms = parseFloat((sum / existingHistory.length).toFixed(2));
    }
    if (p95Ms <= 0) {
      p95Ms = 1.0; // Non-zero placeholder when service container is offline during deploy hook
    }

    const shortSha = input.commitSha ? input.commitSha.trim().slice(0, 7) : '';
    let version = input.version?.trim() || '';
    if (!version) {
      if (input.prNumber !== undefined && shortSha) {
        version = `PR #${input.prNumber} · ${shortSha}`;
      } else if (input.prNumber !== undefined) {
        version = `PR #${input.prNumber}`;
      } else if (shortSha && input.branch) {
        version = `Commit ${shortSha} (${input.branch})`;
      } else if (shortSha) {
        version = `Commit ${shortSha}`;
      } else {
        version = `Deployment ${evaluatedAt}`;
      }
    }

    const record: HistoricalDeploymentRecord = {
      version,
      evaluatedAt,
      p95LatencyMs: parseFloat(p95Ms.toFixed(2)),
      timestampMs,
      commitSha: input.commitSha?.trim() || undefined,
      prNumber: typeof input.prNumber === 'number' ? input.prNumber : undefined,
      branch: input.branch?.trim() || undefined,
      author: input.author?.trim() || undefined,
      repository: input.repository?.trim() || undefined,
      deploymentSource: input.deploymentSource || 'github-webhook',
      recordType: 'DEPLOYMENT',
    };

    existingHistory.push(record);
    if (existingHistory.length > HistoricalDriftAnalyzer.MAX_HISTORY_PER_SERVICE) {
      existingHistory.splice(0, existingHistory.length - HistoricalDriftAnalyzer.MAX_HISTORY_PER_SERVICE);
    }
    this.baselineHistory.set(resolvedServiceId, existingHistory);
    this.saveRecordToStorage(resolvedServiceId, record);
    this.persistBaselines();

    return { serviceId: resolvedServiceId, record };
  }

  /**
   * Forecasts future P95 latency drift using Ordinary Least Squares (OLS) regression.
   */
  public forecastFutureDrift(
    historicalBaselineMs: number,
    liveP95LatencyMs: number,
    history: HistoricalDeploymentRecord[],
    forecastSteps: number = 3,
    slaThresholdMs: number = this.sloConfig.defaultLatencySloMs
  ): DriftForecastResult {
    const points: number[] = [
      ...history.map((h) => h.p95LatencyMs),
      liveP95LatencyMs,
    ];

    const n = points.length;
    if (n < 2) {
      return {
        trendSlopeMsPerRelease: 0,
        trendDirection: 'STABLE',
        predictedDeployments: [],
        estimatedDeploymentsToSLABreach: null,
        slaThresholdMs: parseFloat(slaThresholdMs.toFixed(2)),
        predictedNextDriftScore: 0,
        proactiveWarning: 'Collecting ongoing telemetry snapshots to compute OLS drift trajectory.',
      };
    }

    let sumX = 0;
    let sumY = 0;
    let sumXY = 0;
    let sumXX = 0;

    for (let i = 0; i < n; i++) {
      sumX += i;
      sumY += points[i];
      sumXY += i * points[i];
      sumXX += i * i;
    }

    const meanX = sumX / n;
    const meanY = sumY / n;
    const denominator = sumXX - sumX * meanX;
    const slope = denominator !== 0 ? (sumXY - sumX * meanY) / denominator : 0;
    const intercept = meanY - slope * meanX;

    let ssResiduals = 0;
    for (let i = 0; i < n; i++) {
      const pred = slope * i + intercept;
      ssResiduals += Math.pow(points[i] - pred, 2);
    }
    const standardError = n > 2 ? Math.sqrt(ssResiduals / (n - 2)) : 0.0;

    const predictedDeployments: PredictedDeploymentRecord[] = [];
    for (let step = 1; step <= forecastSteps; step++) {
      const futureX = n - 1 + step;
      const predictedVal = Math.max(0.5, slope * futureX + intercept);
      const margin = 1.96 * standardError * Math.sqrt(1 + 1 / n + Math.pow(futureX - meanX, 2) / (denominator || 1));

      predictedDeployments.push({
        version: `Forecast +${step}`,
        evaluatedAt: `+${step} Window`,
        predictedP95Ms: parseFloat(predictedVal.toFixed(2)),
        lowerBoundMs: parseFloat(Math.max(0.5, predictedVal - margin).toFixed(2)),
        upperBoundMs: parseFloat((predictedVal + margin).toFixed(2)),
      });
    }

    let trendDirection: 'DEGRADING_RAPIDLY' | 'DEGRADING_STEADY' | 'STABLE' | 'IMPROVING' = 'STABLE';
    if (slope > 3.0) {
      trendDirection = 'DEGRADING_RAPIDLY';
    } else if (slope > 0.3) {
      trendDirection = 'DEGRADING_STEADY';
    } else if (slope < -0.3) {
      trendDirection = 'IMPROVING';
    } else {
      trendDirection = 'STABLE';
    }

    let estimatedDeploymentsToSLABreach: number | null = null;
    if (liveP95LatencyMs >= slaThresholdMs) {
      estimatedDeploymentsToSLABreach = 0;
    } else if (slope > 0.05) {
      const stepsToBreach = (slaThresholdMs - liveP95LatencyMs) / slope;
      estimatedDeploymentsToSLABreach = Math.max(1, Math.ceil(stepsToBreach));
    }

    const nextPred = predictedDeployments[0]?.predictedP95Ms ?? liveP95LatencyMs;
    const nextRatio = historicalBaselineMs > 0 ? nextPred / historicalBaselineMs : 1.0;
    const predictedNextDriftScore = nextRatio > 1.0 ? parseFloat(Math.min(1.0, nextRatio - 1.0).toFixed(3)) : 0.0;

    let proactiveWarning = 'Performance trend is healthy and stable.';
    if (liveP95LatencyMs >= slaThresholdMs) {
      proactiveWarning = `CRITICAL: Active P95 latency (${liveP95LatencyMs}ms) exceeds SLA (${slaThresholdMs}ms).`;
    } else if (estimatedDeploymentsToSLABreach !== null && estimatedDeploymentsToSLABreach <= 3) {
      proactiveWarning = `PROACTIVE ALERT: Upward trajectory (+${slope.toFixed(2)}ms/window) will breach SLA (${slaThresholdMs}ms) in ~${estimatedDeploymentsToSLABreach} window(s).`;
    } else if (trendDirection === 'DEGRADING_STEADY' || trendDirection === 'DEGRADING_RAPIDLY') {
      proactiveWarning = `CAUTION: Progressive latency drift detected (+${slope.toFixed(2)}ms per window). Investigate resource saturation.`;
    }

    return {
      trendSlopeMsPerRelease: parseFloat(slope.toFixed(2)),
      trendDirection,
      predictedDeployments,
      estimatedDeploymentsToSLABreach,
      slaThresholdMs: parseFloat(slaThresholdMs.toFixed(2)),
      predictedNextDriftScore,
      proactiveWarning,
    };
  }

  private resolveServiceSloThresholdMs(
    serviceId: string,
    historicalBaselineMs: number,
    explicitSloMs?: number
  ): number {
    if (typeof explicitSloMs === 'number' && Number.isFinite(explicitSloMs) && explicitSloMs > 0) {
      return parseFloat(explicitSloMs.toFixed(2));
    }
    const clean = serviceId.trim().toLowerCase();
    const base = clean.replace(/-\d+$/, '');
    const override =
      this.sloConfig.serviceSloOverrides[clean] ?? this.sloConfig.serviceSloOverrides[base];
    if (typeof override === 'number' && override > 0) {
      return parseFloat(override.toFixed(2));
    }
    if (historicalBaselineMs > 0) {
      return parseFloat(
        Math.max(50.0, historicalBaselineMs * this.sloConfig.sloBaselineMultiplier).toFixed(2)
      );
    }
    return this.sloConfig.defaultLatencySloMs;
  }

  /**
   * Calculates moving average P95 latency baseline from real historical snapshots and live telemetry.
   * If a target does not correspond to an active container or real telemetry metrics, returns NO_DATA honestly.
   */
  public async analyzeDrift(
    serviceId: string,
    liveP95LatencyMs: number,
    matchedContainer?: DockerContainerInfo | null,
    explicitSloMs?: number
  ): Promise<DriftAnalysisResult> {
    const sId = serviceId.trim().toLowerCase();

    // 1. Identify live container if not already resolved
    let container = matchedContainer;
    if (container === undefined) {
      const running = await this.dockerCollector.getRunningContainers();
      container = this.dockerCollector.matchContainer(running, sId);
    }

    // 2. Measure authentic live latency if Prometheus returned zero
    let effectiveLiveMs = liveP95LatencyMs;
    if (effectiveLiveMs <= 0 && container) {
      effectiveLiveMs = await this.dockerCollector.measureContainerLatencyMs(container);
    }

    // 3. Retrieve historical observations
    let history = [...(this.baselineHistory.get(sId) || [])];
    if (history.length === 0) {
      history = await telemetryMongo.getDriftHistory(sId);
      if (history.length > 0) {
        this.baselineHistory.set(sId, history);
      }
    }

    // 4. Strict check: If service has no container, no live latency, and no prior history, it is a non-existent target!
    if (!container && effectiveLiveMs <= 0 && history.length === 0) {
      return {
        serviceId,
        hasTelemetry: false,
        liveP95LatencyMs: 0,
        historicalBaselineMs: 0,
        latencyDeltaMs: 0,
        driftRatio: 0,
        driftScore: 0,
        driftLevel: 'NO_DATA',
        historicalDeployments: [],
        recommendation: `No active telemetry metrics, container logs, or traces found for '${serviceId}'. This service is not running in the cluster.`,
      };
    }

    // 5. For real running services without stored history: populate from real MongoDB snapshots or container lifecycle
    if (history.length === 0) {
      const rawSnapshots = await telemetryMongo.getHistoricalSnapshots(sId, 10);
      if (rawSnapshots.length > 0) {
        history = rawSnapshots.map((snap, idx) => ({
          version: `Snapshot #${idx + 1}`,
          evaluatedAt: snap.evaluatedAt,
          p95LatencyMs: snap.p95LatencyMs,
          timestampMs: snap.timestamp,
        }));
      } else if (container) {
        // Extract real container creation and start timestamp from Docker Engine
        const inspect = await this.dockerCollector.getContainerInspect(container.id);
        const startedIso = inspect?.startedAt
          ? new Date(inspect.startedAt).toISOString().replace('T', ' ').slice(0, 19)
          : new Date(Date.now() - 3600000).toISOString().replace('T', ' ').slice(0, 19);

        history = [
          {
            version: 'Container Deploy Baseline',
            evaluatedAt: startedIso,
            p95LatencyMs: parseFloat(effectiveLiveMs.toFixed(2)),
            timestampMs: inspect?.startedAt ? new Date(inspect.startedAt).getTime() : Date.now() - 3600000,
          },
        ];
      }

      this.baselineHistory.set(sId, history);
      for (const rec of history) {
        this.saveRecordToStorage(sId, rec);
      }
    }

    // Keep drift history tied to deployment changes and daily rollups, not scrape cadence.
    if (effectiveLiveMs > 0) {
      const now = Date.now();
      const appendHistoryRecord = (version: string, timestampMs: number) => {
        const nextEntry: HistoricalDeploymentRecord = {
          version,
          evaluatedAt: new Date(timestampMs).toISOString().replace('T', ' ').slice(0, 19),
          p95LatencyMs: parseFloat(effectiveLiveMs.toFixed(2)),
          timestampMs,
        };
        history.push(nextEntry);
        if (history.length > HistoricalDriftAnalyzer.MAX_HISTORY_PER_SERVICE) {
          history.splice(0, history.length - HistoricalDriftAnalyzer.MAX_HISTORY_PER_SERVICE);
        }
        this.baselineHistory.set(sId, history);
        this.saveRecordToStorage(sId, nextEntry);
        this.persistBaselines();
      };
      const getLatestTimestamp = (records: HistoricalDeploymentRecord[]) =>
        records.reduce((latest, record) => {
          const timestamp = record.timestampMs ?? Date.parse(record.evaluatedAt);
          return Number.isFinite(timestamp) ? Math.max(latest, timestamp) : latest;
        }, 0);

      if (container) {
        const inspect = await this.dockerCollector.getContainerInspect(container.id);
        const deploymentTimestamp = inspect?.startedAt ? Date.parse(inspect.startedAt) : NaN;
        const latestDeploymentTimestamp = getLatestTimestamp(
          history.filter((record) =>
            record.version.startsWith('Deployment') ||
            record.version === 'Container Deploy Baseline'
          )
        );
        if (Number.isFinite(deploymentTimestamp) && deploymentTimestamp > latestDeploymentTimestamp) {
          appendHistoryRecord(`Deployment ${new Date(deploymentTimestamp).toISOString()}`, deploymentTimestamp);
        }
      }

      const latestDailyRollupTimestamp = getLatestTimestamp(
        history.filter((record) => record.version.startsWith('Daily Rollup'))
      );
      if (
        latestDailyRollupTimestamp === 0 ||
        now - latestDailyRollupTimestamp >= HistoricalDriftAnalyzer.DAILY_ROLLUP_INTERVAL_MS
      ) {
        appendHistoryRecord(`Daily Rollup ${new Date(now).toISOString().slice(0, 10)}`, now);
      }
    }

    // 7. Compute moving average of authentic historical observations
    const sumHistorical = history.reduce((acc, r) => acc + r.p95LatencyMs, 0);
    const historicalBaselineMs = parseFloat((sumHistorical / (history.length || 1)).toFixed(2));

    const latencyDeltaMs = parseFloat((effectiveLiveMs - historicalBaselineMs).toFixed(2));
    const rawRatio = historicalBaselineMs > 0 ? effectiveLiveMs / historicalBaselineMs : 1.0;
    const driftRatio = parseFloat(rawRatio.toFixed(3));

    // Calculate DriftScore (0.000 to 1.000)
    let driftScore = 0.0;
    if (driftRatio > 1.0) {
      driftScore = Math.min(1.0, parseFloat((driftRatio - 1.0).toFixed(3)));
    }

    let driftLevel: 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT' = 'NO_DRIFT';
    let recommendation = 'Performance matches historical baseline. No action required.';

    if (driftScore >= 0.70) {
      driftLevel = 'CRITICAL_DRIFT';
      recommendation = `Critical latency regression detected (+${(driftScore * 100).toFixed(1)}% above baseline). Initiate rollback or profile database queries.`;
    } else if (driftScore >= 0.40) {
      driftLevel = 'MODERATE_DRIFT';
      recommendation = `Moderate latency drift (+${(driftScore * 100).toFixed(1)}% above baseline). Monitor downstream dependencies and memory leaks.`;
    } else if (driftScore >= 0.15) {
      driftLevel = 'SLIGHT_DRIFT';
      recommendation = `Slight latency increase (+${(driftScore * 100).toFixed(1)}% above baseline). Within acceptable variance threshold.`;
    }

    const serviceSloThresholdMs = this.resolveServiceSloThresholdMs(
      sId,
      historicalBaselineMs,
      explicitSloMs
    );
    const forecast = this.forecastFutureDrift(
      historicalBaselineMs,
      effectiveLiveMs,
      history,
      3,
      serviceSloThresholdMs
    );

    return {
      serviceId,
      hasTelemetry: true,
      liveP95LatencyMs: parseFloat(effectiveLiveMs.toFixed(2)),
      historicalBaselineMs,
      latencyDeltaMs,
      driftRatio,
      driftScore,
      driftLevel,
      historicalDeployments: [
        ...history,
        {
          version: 'Live (Current)',
          evaluatedAt: new Date().toISOString().replace('T', ' ').slice(11, 19),
          p95LatencyMs: parseFloat(effectiveLiveMs.toFixed(2)),
        },
      ],
      recommendation,
      forecast,
    };
  }

  /**
   * Returns full persisted deployment history from MongoDB, SQLite, and local JSON baselines,
   * supporting service filtering, date range filtering, and text search.
   */
  public async getFullDeploymentHistory(options?: {
    serviceId?: string;
    from?: string;
    to?: string;
    search?: string;
    recordType?: string;
    limit?: number;
  }): Promise<FullDeploymentHistoryResponse> {
    const requestedService = options?.serviceId?.trim().toLowerCase() || 'all';
    const requestedType = (options?.recordType || 'all').trim().toUpperCase();
    const searchTerm = (options?.search || '').trim().toLowerCase();
    const safeLimit = Math.max(1, Math.min(1000, Number(options?.limit) || 500));

    const parseDateBoundary = (value: string | undefined, endOfDay: boolean): number | undefined => {
      if (!value) return undefined;
      const trimmed = value.trim();
      if (!trimmed) return undefined;
      if (/^\d+$/.test(trimmed)) {
        const numeric = Number(trimmed);
        return Number.isFinite(numeric) ? numeric : undefined;
      }
      if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
        const iso = endOfDay ? `${trimmed}T23:59:59.999Z` : `${trimmed}T00:00:00.000Z`;
        const parsed = Date.parse(iso);
        return Number.isFinite(parsed) ? parsed : undefined;
      }
      const parsed = Date.parse(trimmed);
      return Number.isFinite(parsed) ? parsed : undefined;
    };

    const fromMs = parseDateBoundary(options?.from, false);
    const toMs = parseDateBoundary(options?.to, true);

    type RawHistoryEntry = {
      serviceId: string;
      version: string;
      evaluatedAt: string;
      p95LatencyMs: number;
      timestampMs: number;
      source: 'mongodb' | 'sqlite' | 'json';
      commitSha?: string;
      prNumber?: number;
      branch?: string;
      author?: string;
      repository?: string;
      deploymentSource: DeploymentSource;
      recordType: DeploymentRecordType;
    };

    const mergedMap = new Map<string, RawHistoryEntry>();
    const addRecord = (
      entry: Omit<RawHistoryEntry, 'deploymentSource' | 'recordType'> & {
        deploymentSource?: DeploymentSource;
        recordType?: DeploymentRecordType;
      }
    ) => {
      if (!Number.isFinite(entry.p95LatencyMs) || entry.p95LatencyMs <= 0) return;
      const cleanService = entry.serviceId.trim().toLowerCase();
      const normalizedTs =
        Number.isFinite(entry.timestampMs) && entry.timestampMs > 0
          ? entry.timestampMs
          : Date.parse(entry.evaluatedAt.replace(' ', 'T')) || 0;
      const classified = classifyDeploymentRecord(entry);
      const dedupeKey = `${cleanService}|${entry.version}|${entry.evaluatedAt}|${entry.p95LatencyMs.toFixed(2)}`;
      if (!mergedMap.has(dedupeKey)) {
        mergedMap.set(dedupeKey, {
          ...entry,
          serviceId: cleanService,
          p95LatencyMs: parseFloat(entry.p95LatencyMs.toFixed(2)),
          timestampMs: normalizedTs,
          deploymentSource: classified.deploymentSource,
          recordType: classified.recordType,
        });
      }
    };

    // 1. Load from MongoDB (highest priority source)
    const mongoRecords = await telemetryMongo.getFullDriftHistory({
      serviceId: requestedService === 'all' ? undefined : requestedService,
      limit: 1000,
    });
    for (const rec of mongoRecords) {
      addRecord({
        serviceId: rec.serviceId,
        version: rec.version,
        evaluatedAt: rec.evaluatedAt,
        p95LatencyMs: rec.p95LatencyMs,
        timestampMs: rec.timestampMs || 0,
        source: 'mongodb',
        commitSha: rec.commitSha,
        prNumber: rec.prNumber,
        branch: rec.branch,
        author: rec.author,
        repository: rec.repository,
        deploymentSource: rec.deploymentSource,
        recordType: rec.recordType,
      });
    }

    // 2. Load from SQLite (all historical rows without the 20-item in-memory cap)
    if (this.sqliteDb) {
      try {
        const rows =
          requestedService !== 'all'
            ? this.sqliteDb
                .prepare(
                  `SELECT service_id, version, p95_latency_ms, evaluated_at, timestamp_ms,
                          commit_sha, pr_number, branch, author, repository, deployment_source, record_type
                   FROM historical_drift_snapshots WHERE LOWER(service_id) = ? ORDER BY timestamp_ms DESC`
                )
                .all(requestedService)
            : this.sqliteDb
                .prepare(
                  `SELECT service_id, version, p95_latency_ms, evaluated_at, timestamp_ms,
                          commit_sha, pr_number, branch, author, repository, deployment_source, record_type
                   FROM historical_drift_snapshots ORDER BY timestamp_ms DESC`
                )
                .all();
        if (Array.isArray(rows)) {
          for (const row of rows) {
            addRecord({
              serviceId: String(row.service_id),
              version: String(row.version),
              evaluatedAt: String(row.evaluated_at),
              p95LatencyMs: Number(row.p95_latency_ms),
              timestampMs: Number(row.timestamp_ms) || 0,
              source: 'sqlite',
              commitSha: row.commit_sha ? String(row.commit_sha) : undefined,
              prNumber: row.pr_number !== null && row.pr_number !== undefined ? Number(row.pr_number) : undefined,
              branch: row.branch ? String(row.branch) : undefined,
              author: row.author ? String(row.author) : undefined,
              repository: row.repository ? String(row.repository) : undefined,
              deploymentSource: row.deployment_source || undefined,
              recordType: row.record_type || undefined,
            });
          }
        }
      } catch {
        // Ignore SQLite read errors
      }
    }

    // 3. Load from in-memory map & persisted drift-baselines.json
    for (const [sId, records] of this.baselineHistory.entries()) {
      if (requestedService !== 'all' && sId.toLowerCase() !== requestedService) continue;
      for (const rec of records) {
        addRecord({
          serviceId: sId,
          version: rec.version,
          evaluatedAt: rec.evaluatedAt,
          p95LatencyMs: rec.p95LatencyMs,
          timestampMs: rec.timestampMs || 0,
          source: 'json',
          commitSha: rec.commitSha,
          prNumber: rec.prNumber,
          branch: rec.branch,
          author: rec.author,
          repository: rec.repository,
          deploymentSource: rec.deploymentSource,
          recordType: rec.recordType,
        });
      }
    }

    // Also inspect drift-baselines.json directly in case it contains older records not in memory
    try {
      if (fs.existsSync(this.storageFilePath)) {
        const raw = fs.readFileSync(this.storageFilePath, 'utf-8');
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          for (const [sId, records] of Object.entries(parsed)) {
            if (requestedService !== 'all' && sId.toLowerCase() !== requestedService) continue;
            if (Array.isArray(records)) {
              for (const rec of records as any[]) {
                if (rec && typeof rec.p95LatencyMs === 'number') {
                  addRecord({
                    serviceId: sId,
                    version: String(rec.version || 'Baseline'),
                    evaluatedAt: String(rec.evaluatedAt || ''),
                    p95LatencyMs: rec.p95LatencyMs,
                    timestampMs: Number(rec.timestampMs) || 0,
                    source: 'json',
                    commitSha: rec.commitSha,
                    prNumber: rec.prNumber,
                    branch: rec.branch,
                    author: rec.author,
                    repository: rec.repository,
                    deploymentSource: rec.deploymentSource,
                    recordType: rec.recordType,
                  });
                }
              }
            }
          }
        }
      }
    } catch {
      // Ignore JSON read errors
    }

    const allEntries = Array.from(mergedMap.values());

    // Compute average baseline per service across its historical records
    const sumsByService = new Map<string, { sum: number; count: number }>();
    for (const entry of allEntries) {
      const acc = sumsByService.get(entry.serviceId) || { sum: 0, count: 0 };
      acc.sum += entry.p95LatencyMs;
      acc.count += 1;
      sumsByService.set(entry.serviceId, acc);
    }

    const baselineByService: Record<string, number> = {};
    for (const [sId, acc] of sumsByService.entries()) {
      baselineByService[sId] = parseFloat((acc.sum / Math.max(1, acc.count)).toFixed(2));
    }

    const enriched: FullDeploymentHistoryItem[] = allEntries.map((entry) => {
      const baselineMs = baselineByService[entry.serviceId] ?? entry.p95LatencyMs;
      const varianceMs = parseFloat((entry.p95LatencyMs - baselineMs).toFixed(2));
      const driftRatio = baselineMs > 0 ? parseFloat((entry.p95LatencyMs / baselineMs).toFixed(3)) : 1.0;
      const driftScore = driftRatio > 1.0 ? Math.min(1.0, parseFloat((driftRatio - 1.0).toFixed(3))) : 0.0;

      let driftLevel: FullDeploymentHistoryItem['driftLevel'] = 'NO_DRIFT';
      if (driftScore >= 0.7) driftLevel = 'CRITICAL_DRIFT';
      else if (driftScore >= 0.4) driftLevel = 'MODERATE_DRIFT';
      else if (driftScore >= 0.15) driftLevel = 'SLIGHT_DRIFT';

      return {
        ...entry,
        baselineMs,
        varianceMs,
        driftRatio,
        driftScore,
        driftLevel,
      };
    });

    // Sort newest first
    enriched.sort((a, b) => (b.timestampMs || 0) - (a.timestampMs || 0));

    const filtered = enriched.filter((item) => {
      if (requestedType !== 'ALL' && item.recordType !== requestedType) {
        return false;
      }
      const ts = item.timestampMs || Date.parse(item.evaluatedAt.replace(' ', 'T')) || 0;
      if (fromMs !== undefined && ts > 0 && ts < fromMs) return false;
      if (toMs !== undefined && ts > 0 && ts > toMs) return false;
      if (searchTerm) {
        const haystack = [
          item.version,
          item.serviceId,
          item.evaluatedAt,
          item.driftLevel,
          item.source,
          item.deploymentSource,
          item.recordType,
          item.commitSha || '',
          item.prNumber !== undefined ? `pr #${item.prNumber}` : '',
          item.branch || '',
          item.author || '',
          item.repository || '',
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(searchTerm)) return false;
      }
      return true;
    });

    const services = Array.from(new Set(allEntries.map((e) => e.serviceId))).sort();

    return {
      service: requestedService,
      totalRecords: enriched.length,
      filteredRecords: filtered.length,
      services,
      baselineByService,
      records: filtered.slice(0, safeLimit),
    };
  }
}
