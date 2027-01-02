import { createServer } from 'node:http';
import { TelemetryCollectorEngine } from './collector.js';
import { HistoricalDriftAnalyzer } from './drift.js';
import { FanOutEngine, type FanOutAnalysisResult } from './fanout.js';
import { telemetryMongo } from './mongodb.js';

const port = Number(process.env.PORT ?? 8787);
const SCRAPE_INTERVAL_MS = Math.max(
  1000,
  Number(process.env.SCRAPE_INTERVAL_MS ?? 15_000) || 15_000
);
const engine = new TelemetryCollectorEngine({
  prometheus: process.env.PROMETHEUS_URL ?? 'http://localhost:9090',
  loki: process.env.LOKI_URL ?? 'http://localhost:3100',
  jaeger: process.env.JAEGER_URL ?? 'http://localhost:16686',
  kubernetes: process.env.KUBERNETES_URL ?? 'http://localhost:8001',
});

const driftAnalyzer = new HistoricalDriftAnalyzer();
const fanOutEngine = new FanOutEngine({
  jaeger: process.env.JAEGER_URL ?? 'http://localhost:16686',
});

// Remembers the services most recently collected via /api/telemetry/snapshot so all downstream modules stay in sync
let lastCollectedServices: string[] = [];
let cachedSnapshotResult: { snapshots: any[]; timestamp: number } | null = null;
let lastBackgroundScrapeAt: number | null = null;
let backgroundScrapeInFlight = false;
const fanOutRefreshState = new Map<string, {
  deploymentSignature: string;
  refreshedAt: number;
  result: FanOutAnalysisResult;
}>();
const FAN_OUT_REFRESH_INTERVAL_MS = 15 * 60 * 1000;

const getCachedSnapshotsForServices = (services: string[], maxAgeMs: number): any[] | null => {
  if (!cachedSnapshotResult || Date.now() - cachedSnapshotResult.timestamp >= maxAgeMs) {
    return null;
  }
  const byId = new Map(
    cachedSnapshotResult.snapshots.map((snap: any) => [snap.serviceId, snap])
  );
  if (!services.every((svc) => byId.has(svc))) {
    return null;
  }
  return services.map((svc) => byId.get(svc));
};

const runBackgroundTelemetryScrape = async (): Promise<void> => {
  if (backgroundScrapeInFlight) return;
  backgroundScrapeInFlight = true;
  try {
    const discovery = await engine.discoverServices();
    const discovered =
      discovery.applicationServices.length > 0
        ? discovery.applicationServices
        : discovery.allServices;
    const services = Array.from(new Set([...lastCollectedServices, ...discovered]));
    if (services.length === 0) return;

    const snapshotResult = await engine.collectServiceSnapshots(services);
    const now = Date.now();
    cachedSnapshotResult = { snapshots: snapshotResult.snapshots, timestamp: now };
    lastBackgroundScrapeAt = now;
    snapshotResult.snapshots.forEach((s) => telemetryMongo.saveRawSnapshot(s).catch(() => {}));
  } catch (err: any) {
    console.warn('[TelemetryCollector] Background 15s scrape failed:', err?.message || err);
  } finally {
    backgroundScrapeInFlight = false;
  }
};

const sendJson = (response: import('node:http').ServerResponse, status: number, body: unknown) => {
  response.writeHead(status, { 'content-type': 'application/json', 'access-control-allow-origin': '*' });
  response.end(JSON.stringify(body));
};

const readJsonBody = async (req: import('node:http').IncomingMessage): Promise<any> => {
  return new Promise((resolve, reject) => {
    let body = '';
    req.on('data', (chunk) => (body += chunk));
    req.on('end', () => {
      try {
        resolve(body ? JSON.parse(body) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
};

createServer(async (request, response) => {
  const url = new URL(request.url ?? '/', `http://${request.headers.host ?? 'localhost'}`);
  if (request.method === 'OPTIONS') return sendJson(response, 204, {});
  const isAllowedPost =
    request.method === 'POST' &&
    (url.pathname === '/api/telemetry/report/save' ||
      url.pathname === '/api/telemetry/pscore-history' ||
      url.pathname === '/api/telemetry/drift/deployments');
  if (request.method !== 'GET' && !isAllowedPost) {
    return sendJson(response, 405, { error: 'Method not allowed' });
  }

  if (url.pathname === '/health') {
    return sendJson(response, 200, {
      status: 'ok',
      service: 'telemetry-collector',
      lastCollectedServices,
      scrapeIntervalMs: SCRAPE_INTERVAL_MS,
      lastBackgroundScrapeAt,
    });
  }

  if (url.pathname === '/api/telemetry/snapshot') {
    const servicesParam = url.searchParams.get('services');
    const forceFresh = url.searchParams.get('fresh') === 'true';
    let services: string[] = [];
    if (servicesParam) {
      services = servicesParam.split(',').map((s) => s.trim()).filter(Boolean);
      if (services.length > 0) {
        lastCollectedServices = Array.from(new Set(services));
      }
    } else if (lastCollectedServices.length > 0) {
      services = [...lastCollectedServices];
    } else {
      const discovery = await engine.discoverServices();
      services = discovery.applicationServices.length > 0 ? discovery.applicationServices : discovery.allServices;
    }
    if (services.length === 0) return sendJson(response, 200, { requestedServices: [], collectedAt: Date.now(), snapshots: [], errors: [] });
    const uniqueServices = [...new Set(services)];
    if (!forceFresh) {
      const cached = getCachedSnapshotsForServices(uniqueServices, SCRAPE_INTERVAL_MS);
      if (cached && cachedSnapshotResult) {
        return sendJson(response, 200, {
          requestedServices: uniqueServices,
          collectedAt: cachedSnapshotResult.timestamp,
          snapshots: cached,
          errors: [],
          cached: true,
        });
      }
    }
    const snapshotResult = await engine.collectServiceSnapshots(uniqueServices);
    cachedSnapshotResult = { snapshots: snapshotResult.snapshots, timestamp: Date.now() };
    snapshotResult.snapshots.forEach((s) => telemetryMongo.saveRawSnapshot(s).catch(() => {}));
    return sendJson(response, 200, snapshotResult);
  }

  if (url.pathname === '/api/telemetry/discovered-services') {
    const discovery = await engine.discoverServices();
    const mergedAppServices = Array.from(
      new Set([...lastCollectedServices, ...discovery.applicationServices])
    );
    const mergedAllServices = Array.from(
      new Set([...lastCollectedServices, ...discovery.allServices])
    );
    return sendJson(response, 200, {
      ...discovery,
      lastCollectedServices,
      applicationServices: mergedAppServices,
      allServices: mergedAllServices,
    });
  }

  if (url.pathname === '/api/telemetry/phase3') {
    let services: string[] = [];
    const requested = url.searchParams.get('services');

    if (requested) {
      services = requested.split(',').map((s) => s.trim()).filter(Boolean);
    } else if (lastCollectedServices.length > 0) {
      services = [...lastCollectedServices];
    } else {
      const discovery = await engine.discoverServices();
      services = discovery.applicationServices.length > 0 ? discovery.applicationServices : discovery.allServices;
    }

    if (services.length === 0) {
      return sendJson(response, 200, {
        pipeline: 'Phase 3: Core Signal Sub-Modules (Drift Analysis & Fan-Out Engine)',
        requestedServices: [],
        evaluatedAt: Date.now(),
        historicalDriftAnalysis: [],
        fanOutTopologyAnalysis: [],
      });
    }

    let snapshots = getCachedSnapshotsForServices(services, SCRAPE_INTERVAL_MS);

    if (!snapshots) {
      const snapshotData = await engine.collectServiceSnapshots(services);
      snapshots = snapshotData.snapshots;
      cachedSnapshotResult = { snapshots, timestamp: Date.now() };
      snapshots.forEach((s) => telemetryMongo.saveRawSnapshot(s).catch(() => {}));
    }

    const runningContainers = await (engine as any).dockerCollector?.getRunningContainers().catch(() => []) ?? [];
    const deploymentSignature = runningContainers
      .map((container: { id: string }) => container.id)
      .sort()
      .join(',');

    const driftResults = await Promise.all(
      services.map(async (serviceId) => {
        const snap = snapshots.find((s: any) => s.serviceId === serviceId);
        const liveP95 = snap ? (snap.prometheus.p95LatencyMs || snap.prometheus.avgResponseTimeMs || 0) : 0;
        const matched = (engine as any).dockerCollector?.matchContainer(runningContainers, serviceId) || null;
        return driftAnalyzer.analyzeDrift(serviceId, liveP95, matched);
      })
    );

    const fanOutResults = await Promise.all(
      services.map(async (serviceId) => {
        const snap = snapshots.find((s: any) => s.serviceId === serviceId);
        const liveLatency = snap ? (snap.prometheus.avgResponseTimeMs || 0) : 0;
        const previous = fanOutRefreshState.get(serviceId);
        const deploymentChanged = previous?.deploymentSignature !== deploymentSignature;
        const refreshDue =
          !previous || Date.now() - previous.refreshedAt >= FAN_OUT_REFRESH_INTERVAL_MS;
        if (!deploymentChanged && !refreshDue && previous) {
          return previous.result;
        }
        const result = await fanOutEngine.analyzeTopology(
          serviceId,
          liveLatency,
          true
        );
        fanOutRefreshState.set(serviceId, {
          deploymentSignature,
          refreshedAt: Date.now(),
          result,
        });
        return result;
      })
    );

    return sendJson(response, 200, {
      pipeline: 'Phase 3: Core Signal Sub-Modules (Drift Analysis & Fan-Out Engine)',
      requestedServices: services,
      evaluatedAt: Date.now(),
      historicalDriftAnalysis: driftResults,
      fanOutTopologyAnalysis: fanOutResults,
    });
  }

  if (url.pathname === '/api/telemetry/drift/history' && request.method === 'GET') {
    const service = url.searchParams.get('service') || 'all';
    const from = url.searchParams.get('from') || undefined;
    const to = url.searchParams.get('to') || undefined;
    const search = url.searchParams.get('search') || undefined;
    const recordType = url.searchParams.get('type') || 'all';
    const limit = Number(url.searchParams.get('limit') || 500);
    const historyResponse = await driftAnalyzer.getFullDeploymentHistory({
      serviceId: service,
      from,
      to,
      search,
      recordType,
      limit,
    });
    return sendJson(response, 200, historyResponse);
  }

  if (url.pathname === '/api/telemetry/drift/deployments' && request.method === 'POST') {
    try {
      const payload = await readJsonBody(request);
      const rawServices: string[] = Array.isArray(payload.services)
        ? payload.services.map((s: unknown) => String(s).trim()).filter(Boolean)
        : payload.serviceId
          ? [String(payload.serviceId).trim()].filter(Boolean)
          : [];

      if (rawServices.length === 0) {
        return sendJson(response, 400, {
          success: false,
          error: 'At least one serviceId or services[] entry is required',
        });
      }

      const resolvedTargets = await Promise.all(
        rawServices.map((svc) => driftAnalyzer.resolveServiceId(svc))
      );
      const uniqueResolvedIds = Array.from(new Set(resolvedTargets.map((t) => t.resolvedServiceId)));

      let liveSnapshots: any[] = [];
      if (typeof payload.p95LatencyMs !== 'number') {
        try {
          const snapRes = await engine.collectServiceSnapshots(uniqueResolvedIds);
          liveSnapshots = snapRes.snapshots || [];
        } catch {
          liveSnapshots = [];
        }
      }

      const recorded = await Promise.all(
        uniqueResolvedIds.map(async (serviceId) => {
          const snap = liveSnapshots.find((s: any) => s.serviceId === serviceId);
          const liveP95 =
            typeof payload.p95LatencyMs === 'number' && payload.p95LatencyMs > 0
              ? payload.p95LatencyMs
              : snap
                ? snap.prometheus.p95LatencyMs || snap.prometheus.avgResponseTimeMs || 0
                : 0;

          return driftAnalyzer.recordDeployment({
            serviceId,
            version: payload.version ? String(payload.version) : undefined,
            p95LatencyMs: liveP95,
            timestampMs: typeof payload.timestampMs === 'number' ? payload.timestampMs : undefined,
            commitSha: payload.commitSha ? String(payload.commitSha) : undefined,
            prNumber: typeof payload.prNumber === 'number' ? payload.prNumber : undefined,
            branch: payload.branch ? String(payload.branch) : undefined,
            author: payload.author ? String(payload.author) : undefined,
            repository: payload.repository ? String(payload.repository) : undefined,
            deploymentSource: payload.deploymentSource || 'github-webhook',
          });
        })
      );

      return sendJson(response, 200, {
        success: true,
        recordedCount: recorded.length,
        deployments: recorded,
      });
    } catch (err: any) {
      return sendJson(response, 400, {
        success: false,
        error: err?.message || 'Invalid deployment payload',
      });
    }
  }

  if (url.pathname === '/api/telemetry/report/save' && request.method === 'POST') {
    try {
      const payload = await readJsonBody(request);
      const res = await telemetryMongo.savePScoreReport(payload);
      return sendJson(response, 200, res);
    } catch (err: any) {
      return sendJson(response, 400, { success: false, error: err?.message || 'Invalid JSON body' });
    }
  }

  if (url.pathname === '/api/telemetry/report/history' && request.method === 'GET') {
    const service = url.searchParams.get('service') || undefined;
    const limit = Number(url.searchParams.get('limit') || 20);
    const history = await telemetryMongo.getPScoreReportHistory(service, limit);
    return sendJson(response, 200, { service: service || 'all', count: history.length, history });
  }

  if (url.pathname === '/api/telemetry/pscore-history' && request.method === 'POST') {
    try {
      const payload = await readJsonBody(request);
      const res = await telemetryMongo.savePScoreHistoryPoint(payload);
      return sendJson(response, 200, res);
    } catch (err: any) {
      return sendJson(response, 400, { success: false, error: err?.message || 'Invalid JSON body' });
    }
  }

  if (url.pathname === '/api/telemetry/pscore-history' && request.method === 'GET') {
    const limit = Number(url.searchParams.get('limit') || 60);
    const history = await telemetryMongo.getPScoreHistory(limit);
    return sendJson(response, 200, { count: history.length, history });
  }

  return sendJson(response, 404, { error: 'Route not found' });
}).listen(port, () => {
  console.log(
    `Telemetry collector listening on http://localhost:${port} (background scrape every ${SCRAPE_INTERVAL_MS / 1000}s)`
  );
  // Kick off an immediate scrape and continue scraping on a fixed 15-second cadence
  runBackgroundTelemetryScrape().catch(() => {});
  setInterval(() => {
    runBackgroundTelemetryScrape().catch(() => {});
  }, SCRAPE_INTERVAL_MS);
});
