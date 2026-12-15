import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  X,
  History,
  Search,
  Calendar,
  RefreshCw,
  ArrowUpDown,
  AlertTriangle,
  CheckCircle2,
  Info,
  Download,
  RotateCcw,
  Database,
  Layers,
  GitBranch,
  GitPullRequest,
  GitCommitHorizontal
} from 'lucide-react';

export interface DeploymentHistoryRecord {
  serviceId: string;
  version: string;
  evaluatedAt: string;
  p95LatencyMs: number;
  timestampMs?: number;
  baselineMs: number;
  varianceMs: number;
  driftRatio: number;
  driftScore: number;
  driftLevel: 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT';
  source?: 'mongodb' | 'sqlite' | 'json' | 'session';
  commitSha?: string;
  prNumber?: number;
  branch?: string;
  author?: string;
  repository?: string;
  deploymentSource?: 'github-webhook' | 'docker' | 'daily-rollup' | 'legacy-snapshot' | 'manual';
  recordType?: 'DEPLOYMENT' | 'ROLLUP' | 'SNAPSHOT';
}

interface DeploymentHistoryApiResponse {
  service: string;
  totalRecords: number;
  filteredRecords: number;
  services: string[];
  baselineByService: Record<string, number>;
  records: DeploymentHistoryRecord[];
}

interface DeploymentHistoryModalProps {
  isOpen: boolean;
  onClose: () => void;
  selectedServiceId: string;
}

type DatePreset = 'ALL' | '7D' | '30D' | '90D';
type DriftFilter = 'ALL' | 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT';
type RecordTypeFilter = 'ALL' | 'DEPLOYMENT' | 'ROLLUP' | 'SNAPSHOT';

function inferRecordType(record: DeploymentHistoryRecord): 'DEPLOYMENT' | 'ROLLUP' | 'SNAPSHOT' {
  if (record.recordType) return record.recordType;
  const v = (record.version || '').trim();
  if (v.startsWith('Daily Rollup')) return 'ROLLUP';
  if (v.startsWith('Snapshot #')) return 'SNAPSHOT';
  return 'DEPLOYMENT';
}

function formatDateInput(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function parseRecordTimestamp(record: { timestampMs?: number; evaluatedAt: string }): number {
  if (record.timestampMs && Number.isFinite(record.timestampMs)) return record.timestampMs;
  if (!record.evaluatedAt) return 0;
  const parsed = Date.parse(record.evaluatedAt.replace(' ', 'T'));
  return Number.isFinite(parsed) ? parsed : 0;
}

export const DeploymentHistoryModal: React.FC<DeploymentHistoryModalProps> = ({
  isOpen,
  onClose,
  selectedServiceId,
}) => {
  const [scope, setScope] = useState<'service' | 'all'>(() =>
    selectedServiceId ? 'service' : 'all'
  );
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [fromDate, setFromDate] = useState<string>('');
  const [toDate, setToDate] = useState<string>('');
  const [datePreset, setDatePreset] = useState<DatePreset>('ALL');
  const [driftFilter, setDriftFilter] = useState<DriftFilter>('ALL');
  const [recordTypeFilter, setRecordTypeFilter] = useState<RecordTypeFilter>('DEPLOYMENT');
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc');

  const [records, setRecords] = useState<DeploymentHistoryRecord[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [fetchError, setFetchError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedServiceId && scope === 'service') {
      setScope('all');
    }
  }, [selectedServiceId, scope]);

  const applyLoadedRecords = useCallback((loaded: DeploymentHistoryRecord[]) => {
    setRecords(loaded);
    const hasDeployments = loaded.some((r) => inferRecordType(r) === 'DEPLOYMENT');
    setRecordTypeFilter((prev) => {
      if (prev === 'DEPLOYMENT' && !hasDeployments && loaded.length > 0) {
        return 'ALL';
      }
      return prev;
    });
  }, []);

  const fetchHistory = useCallback(async () => {
    setIsLoading(true);
    setFetchError(null);
    const serviceParam = scope === 'all' || !selectedServiceId ? 'all' : selectedServiceId;
    const query = new URLSearchParams({
      service: serviceParam,
      limit: '500',
    });

    try {
      let response: Response;
      try {
        response = await fetch(`/api/telemetry/drift/history?${query.toString()}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
      } catch {
        response = await fetch(`http://localhost:8787/api/telemetry/drift/history?${query.toString()}`);
      }

      if (!response.ok) {
        throw new Error(`Telemetry Collector returned HTTP ${response.status}`);
      }

      const json: DeploymentHistoryApiResponse = await response.json();
      if (json && Array.isArray(json.records)) {
        applyLoadedRecords(json.records);
      } else {
        setRecords([]);
      }
    } catch (err: any) {
      setRecords([]);
      setFetchError(
        err?.message ||
          'Unable to reach Telemetry Collector (:8787). Start or rebuild telemetry-collector to query deployment history.'
      );
    } finally {
      setIsLoading(false);
    }
  }, [scope, selectedServiceId, applyLoadedRecords]);

  useEffect(() => {
    if (!isOpen) return;
    fetchHistory();
  }, [isOpen, fetchHistory]);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  const applyDatePreset = (preset: DatePreset) => {
    setDatePreset(preset);
    if (preset === 'ALL') {
      setFromDate('');
      setToDate('');
      return;
    }
    const now = new Date();
    const days = preset === '7D' ? 7 : preset === '30D' ? 30 : 90;
    const start = new Date(now.getTime() - days * 24 * 60 * 60 * 1000);
    setFromDate(formatDateInput(start));
    setToDate(formatDateInput(now));
  };

  const resetFilters = () => {
    setSearchQuery('');
    setFromDate('');
    setToDate('');
    setDatePreset('ALL');
    setDriftFilter('ALL');
    setRecordTypeFilter('ALL');
  };

  const hasActiveFilters =
    searchQuery.trim() !== '' ||
    fromDate !== '' ||
    toDate !== '' ||
    driftFilter !== 'ALL' ||
    recordTypeFilter !== 'ALL';

  const typeCounts = useMemo(() => {
    let deployment = 0;
    let rollup = 0;
    let snapshot = 0;
    for (const r of records) {
      const t = inferRecordType(r);
      if (t === 'DEPLOYMENT') deployment += 1;
      else if (t === 'ROLLUP') rollup += 1;
      else snapshot += 1;
    }
    return { deployment, rollup, snapshot, all: records.length };
  }, [records]);

  const filteredRecords = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const fromMs = fromDate ? Date.parse(`${fromDate}T00:00:00.000Z`) : undefined;
    const toMs = toDate ? Date.parse(`${toDate}T23:59:59.999Z`) : undefined;

    const list = records.filter((item) => {
      if (recordTypeFilter !== 'ALL' && inferRecordType(item) !== recordTypeFilter) {
        return false;
      }

      if (driftFilter !== 'ALL' && item.driftLevel !== driftFilter) {
        return false;
      }

      const ts = parseRecordTimestamp(item);
      if (fromMs !== undefined && Number.isFinite(fromMs)) {
        if (ts > 0) {
          if (ts < fromMs) return false;
        } else if (item.evaluatedAt.slice(0, 10) < fromDate) {
          return false;
        }
      }
      if (toMs !== undefined && Number.isFinite(toMs)) {
        if (ts > 0) {
          if (ts > toMs) return false;
        } else if (item.evaluatedAt.slice(0, 10) > toDate) {
          return false;
        }
      }

      if (q) {
        const haystack = [
          item.version,
          item.serviceId,
          item.evaluatedAt,
          item.driftLevel,
          item.source || '',
          item.deploymentSource || '',
          item.commitSha || '',
          item.prNumber !== undefined ? `pr #${item.prNumber}` : '',
          item.branch || '',
          item.author || '',
          item.repository || '',
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }

      return true;
    });

    return [...list].sort((a, b) => {
      const diff = parseRecordTimestamp(b) - parseRecordTimestamp(a);
      return sortOrder === 'desc' ? diff : -diff;
    });
  }, [records, searchQuery, fromDate, toDate, driftFilter, recordTypeFilter, sortOrder]);

  const summary = useMemo(() => {
    if (filteredRecords.length === 0) {
      return { avgMs: 0, minMs: 0, maxMs: 0, alerts: 0 };
    }
    let sum = 0;
    let min = Infinity;
    let max = -Infinity;
    let alerts = 0;
    for (const r of filteredRecords) {
      sum += r.p95LatencyMs;
      if (r.p95LatencyMs < min) min = r.p95LatencyMs;
      if (r.p95LatencyMs > max) max = r.p95LatencyMs;
      if (r.driftLevel === 'MODERATE_DRIFT' || r.driftLevel === 'CRITICAL_DRIFT') {
        alerts += 1;
      }
    }
    return {
      avgMs: sum / filteredRecords.length,
      minMs: min,
      maxMs: max,
      alerts,
    };
  }, [filteredRecords]);

  const handleExportCsv = () => {
    if (filteredRecords.length === 0) return;
    const header = [
      'Service',
      'Release / Deployment',
      'Evaluated At',
      'P95 Latency (ms)',
      'Baseline (ms)',
      'Variance (ms)',
      'Drift Level',
      'Source',
    ];
    const csvRows = [
      header.join(','),
      ...filteredRecords.map((r) =>
        [
          r.serviceId,
          `"${r.version.replace(/"/g, '""')}"`,
          `"${r.evaluatedAt}"`,
          r.p95LatencyMs.toFixed(2),
          r.baselineMs.toFixed(2),
          r.varianceMs.toFixed(2),
          r.driftLevel,
          r.source || 'persisted',
        ].join(',')
      ),
    ];
    const blob = new Blob([csvRows.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `deployment-history-${scope === 'all' ? 'all-services' : selectedServiceId}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const renderDriftBadge = (level: DeploymentHistoryRecord['driftLevel']) => {
    switch (level) {
      case 'CRITICAL_DRIFT':
        return (
          <span className="inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[10px] font-semibold text-rose-400">
            <AlertTriangle className="h-3 w-3" />
            Critical
          </span>
        );
      case 'MODERATE_DRIFT':
        return (
          <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-400">
            <AlertTriangle className="h-3 w-3" />
            Moderate
          </span>
        );
      case 'SLIGHT_DRIFT':
        return (
          <span className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] font-semibold text-sky-400">
            <Info className="h-3 w-3" />
            Slight
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-400">
            <CheckCircle2 className="h-3 w-3" />
            Healthy
          </span>
        );
    }
  };

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-[#05070B]/80 backdrop-blur-md animate-in fade-in duration-150"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="deployment-history-title"
    >
      <div
        className="relative flex h-full w-full max-w-4xl flex-col border-l border-white/[0.1] bg-[#101520] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Drawer Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#141A27]/80 px-7 py-5">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/15 text-sky-400">
              <History className="h-5 w-5" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2
                  id="deployment-history-title"
                  className="text-base font-bold tracking-tight text-text-primary"
                >
                  Past Deployment History
                </h2>
                <span className="rounded border border-border bg-surface px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-400">
                  {scope === 'all' ? 'All Services' : selectedServiceId}
                </span>
                <span className="rounded-full border border-border/80 bg-surface-secondary px-2 py-0.5 font-mono text-[10px] text-text-muted">
                  {filteredRecords.length} / {records.length} records
                </span>
              </div>
              <p className="mt-0.5 text-xs text-text-secondary">
                Inspect archived release baselines, compare past P95 latency, and filter by date or version.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {/* Scope Toggle */}
            <div className="inline-flex rounded-lg border border-border bg-surface p-0.5 text-[11px] font-medium">
              <button
                type="button"
                disabled={!selectedServiceId}
                onClick={() => setScope('service')}
                className={`rounded-md px-2.5 py-1 transition-colors disabled:opacity-40 ${
                  scope === 'service'
                    ? 'bg-sky-500/20 text-sky-400 font-semibold'
                    : 'text-text-secondary hover:text-text-primary'
                }`}
              >
                Current Service
              </button>
              <button
                type="button"
                onClick={() => setScope('all')}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors ${
                  scope === 'all'
                    ? 'bg-sky-500/20 text-sky-400 font-semibold'
                    : 'text-text-secondary hover:text-text-primary'
                }`}
              >
                <Layers className="h-3 w-3" />
                All Services
              </button>
            </div>

            <button
              type="button"
              onClick={fetchHistory}
              disabled={isLoading}
              title="Refresh history"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-surface text-text-secondary hover:text-text-primary disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin text-sky-400' : ''}`} />
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close deployment history"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-surface text-text-secondary hover:border-rose-500/40 hover:text-rose-400"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Search & Date Filters Bar */}
        <div className="space-y-3 border-b border-border/60 bg-surface-secondary/20 px-6 py-4">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
            {/* Search Input */}
            <div className="relative md:col-span-5">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-text-muted" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search release, deployment, service, date..."
                className="w-full rounded-lg border border-border bg-surface py-2 pl-9 pr-8 text-xs text-text-primary placeholder:text-text-muted focus:border-sky-400 focus:outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  aria-label="Clear search"
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-muted hover:text-text-primary"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {/* From Date */}
            <div className="md:col-span-3">
              <label className="relative flex items-center">
                <Calendar className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-text-muted" />
                <input
                  type="date"
                  value={fromDate}
                  onChange={(e) => {
                    setFromDate(e.target.value);
                    setDatePreset('ALL');
                  }}
                  aria-label="From date"
                  className="w-full rounded-lg border border-border bg-surface py-2 pl-8 pr-2.5 font-mono text-xs text-text-primary focus:border-sky-400 focus:outline-none"
                />
              </label>
            </div>

            {/* To Date */}
            <div className="md:col-span-3">
              <label className="relative flex items-center">
                <Calendar className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-text-muted" />
                <input
                  type="date"
                  value={toDate}
                  onChange={(e) => {
                    setToDate(e.target.value);
                    setDatePreset('ALL');
                  }}
                  aria-label="To date"
                  className="w-full rounded-lg border border-border bg-surface py-2 pl-8 pr-2.5 font-mono text-xs text-text-primary focus:border-sky-400 focus:outline-none"
                />
              </label>
            </div>

            {/* Sort Toggle */}
            <div className="md:col-span-1 flex justify-end">
              <button
                type="button"
                onClick={() => setSortOrder((prev) => (prev === 'desc' ? 'asc' : 'desc'))}
                title={sortOrder === 'desc' ? 'Sorted: Newest first' : 'Sorted: Oldest first'}
                className="inline-flex h-[34px] w-full items-center justify-center gap-1 rounded-lg border border-border bg-surface px-2.5 text-xs text-text-secondary hover:border-sky-400/50 hover:text-text-primary"
              >
                <ArrowUpDown className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* Record Type Filter Row */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-[11px] font-medium text-text-muted">Type:</span>
              {(
                [
                  { id: 'DEPLOYMENT', label: 'Code Deployments', count: typeCounts.deployment },
                  { id: 'ROLLUP', label: 'Daily Rollups', count: typeCounts.rollup },
                  { id: 'SNAPSHOT', label: 'Legacy Snapshots', count: typeCounts.snapshot },
                  { id: 'ALL', label: 'All Records', count: typeCounts.all },
                ] as Array<{ id: RecordTypeFilter; label: string; count: number }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setRecordTypeFilter(opt.id)}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                    recordTypeFilter === opt.id
                      ? 'border-sky-500/40 bg-sky-500/15 text-sky-400'
                      : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                  }`}
                >
                  <span>{opt.label}</span>
                  <span className="rounded bg-surface-secondary/80 px-1 font-mono text-[10px] text-text-muted">
                    {opt.count}
                  </span>
                </button>
              ))}
            </div>
          </div>

          {/* Quick Date Presets & Drift Level Filter Pills */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-[11px] font-medium text-text-muted">Range:</span>
              {(['ALL', '7D', '30D', '90D'] as DatePreset[]).map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => applyDatePreset(preset)}
                  className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    datePreset === preset && (preset !== 'ALL' || (!fromDate && !toDate))
                      ? 'border-sky-500/40 bg-sky-500/15 text-sky-400'
                      : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                  }`}
                >
                  {preset === 'ALL' ? 'All Time' : `Last ${preset}`}
                </button>
              ))}

              <span className="mx-1.5 h-3.5 w-px bg-border" />

              <span className="mr-1 text-[11px] font-medium text-text-muted">Status:</span>
              {(
                [
                  { id: 'ALL', label: 'All' },
                  { id: 'NO_DRIFT', label: 'Healthy' },
                  { id: 'SLIGHT_DRIFT', label: 'Slight' },
                  { id: 'MODERATE_DRIFT', label: 'Moderate' },
                  { id: 'CRITICAL_DRIFT', label: 'Critical' },
                ] as Array<{ id: DriftFilter; label: string }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setDriftFilter(opt.id)}
                  className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    driftFilter === opt.id
                      ? 'border-brand-perf/40 bg-brand-perf/15 text-brand-perf'
                      : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {hasActiveFilters && (
              <button
                type="button"
                onClick={resetFilters}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-400 hover:underline"
              >
                <RotateCcw className="h-3 w-3" />
                Reset Filters
              </button>
            )}
          </div>
        </div>

        {/* Summary KPI Strip */}
        <div className="grid grid-cols-2 gap-3 border-b border-border/60 px-6 py-3 sm:grid-cols-4">
          <div className="rounded-lg border border-border/70 bg-surface-secondary/30 px-3 py-2">
            <p className="text-[10px] font-medium uppercase tracking-wider text-text-muted">
              Deployments
            </p>
            <p className="mt-0.5 font-mono text-base font-bold text-text-primary">
              {filteredRecords.length}
            </p>
          </div>
          <div className="rounded-lg border border-border/70 bg-surface-secondary/30 px-3 py-2">
            <p className="text-[10px] font-medium uppercase tracking-wider text-text-muted">
              Avg P95 Latency
            </p>
            <p className="mt-0.5 font-mono text-base font-bold text-sky-400">
              {summary.avgMs.toFixed(1)} <span className="text-xs font-normal text-text-muted">ms</span>
            </p>
          </div>
          <div className="rounded-lg border border-border/70 bg-surface-secondary/30 px-3 py-2">
            <p className="text-[10px] font-medium uppercase tracking-wider text-text-muted">
              Min / Max P95
            </p>
            <p className="mt-0.5 font-mono text-sm font-bold text-text-primary">
              {summary.minMs.toFixed(1)} / {summary.maxMs.toFixed(1)}{' '}
              <span className="text-xs font-normal text-text-muted">ms</span>
            </p>
          </div>
          <div className="rounded-lg border border-border/70 bg-surface-secondary/30 px-3 py-2">
            <p className="text-[10px] font-medium uppercase tracking-wider text-text-muted">
              Drift Regressions
            </p>
            <p
              className={`mt-0.5 font-mono text-base font-bold ${
                summary.alerts > 0 ? 'text-amber-400' : 'text-emerald-400'
              }`}
            >
              {summary.alerts}
            </p>
          </div>
        </div>

        {/* Backend Error Notice */}
        {fetchError && (
          <div className="flex items-center justify-between gap-2 border-b border-rose-500/20 bg-rose-500/5 px-6 py-2.5 text-[11px] text-rose-300">
            <div className="flex items-center gap-2">
              <Database className="h-3.5 w-3.5 shrink-0" />
              <span>{fetchError}</span>
            </div>
            <button
              type="button"
              onClick={fetchHistory}
              className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20"
            >
              Retry
            </button>
          </div>
        )}

        {/* Scrollable Table Body */}
        <div className="flex-1 overflow-y-auto">
          {isLoading ? (
            <div className="space-y-3 p-6">
              {[1, 2, 3, 4, 5, 6].map((i) => (
                <div
                  key={i}
                  className="h-11 rounded-lg border border-border/60 bg-surface-secondary/30 animate-pulse"
                />
              ))}
            </div>
          ) : filteredRecords.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <History className="h-10 w-10 text-text-muted/60" />
              <h3 className="mt-3 text-sm font-semibold text-text-primary">
                No Matching Deployment Records
              </h3>
              <p className="mt-1 max-w-sm text-xs text-text-secondary">
                {hasActiveFilters
                  ? 'No past deployments matched your search or date range criteria.'
                  : 'No historical deployment baselines have been persisted for this service yet.'}
              </p>
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-400 hover:bg-sky-500/20"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Clear All Filters
                </button>
              )}
            </div>
          ) : (
            <table className="w-full text-left text-xs font-mono">
              <thead className="sticky top-0 z-10 border-b border-border/70 bg-surface-secondary/90 text-[11px] uppercase text-text-muted backdrop-blur-sm">
                <tr>
                  <th className="px-5 py-3 font-medium">Release / Deployment</th>
                  {scope === 'all' && <th className="px-4 py-3 font-medium">Service</th>}
                  <th className="px-4 py-3 font-medium">Evaluated At</th>
                  <th className="px-4 py-3 font-medium">P95 Latency</th>
                  <th className="px-4 py-3 font-medium">vs Baseline</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40 text-text-secondary">
                {filteredRecords.map((item, idx) => (
                  <tr
                    key={`${item.serviceId}-${item.version}-${item.evaluatedAt}-${idx}`}
                    className="transition-colors hover:bg-surface-secondary/35"
                  >
                    <td className="px-5 py-3 font-semibold text-text-primary">
                      <div className="flex items-center gap-1.5">
                        {item.prNumber !== undefined ? (
                          <GitPullRequest className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                        ) : item.commitSha ? (
                          <GitCommitHorizontal className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                        ) : null}
                        <span>{item.version}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] font-normal text-text-muted">
                        {item.deploymentSource === 'github-webhook' && (
                          <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.2 text-emerald-400">
                            GitHub Webhook
                          </span>
                        )}
                        {item.branch && (
                          <span className="inline-flex items-center gap-0.5 rounded border border-border bg-surface-secondary/60 px-1.5 py-0.2 text-sky-300">
                            <GitBranch className="h-2.5 w-2.5" />
                            {item.branch}
                          </span>
                        )}
                        {item.commitSha && (
                          <span className="font-mono text-text-secondary">
                            {item.commitSha.slice(0, 7)}
                          </span>
                        )}
                        {item.author && <span>by {item.author}</span>}
                        {!item.deploymentSource && item.source && (
                          <span className="uppercase">{item.source}</span>
                        )}
                      </div>
                    </td>
                    {scope === 'all' && (
                      <td className="px-4 py-3">
                        <span className="rounded border border-border bg-surface-secondary/60 px-2 py-0.5 text-[11px] text-sky-300">
                          {item.serviceId}
                        </span>
                      </td>
                    )}
                    <td className="px-4 py-3 text-text-muted whitespace-nowrap">
                      {item.evaluatedAt}
                    </td>
                    <td className="px-4 py-3 font-semibold text-text-primary whitespace-nowrap">
                      {item.p95LatencyMs.toFixed(1)} ms
                    </td>
                    <td
                      className={`px-4 py-3 whitespace-nowrap ${
                        item.varianceMs > 0 ? 'text-amber-400' : 'text-emerald-400'
                      }`}
                    >
                      {item.varianceMs > 0
                        ? `+${item.varianceMs.toFixed(1)} ms`
                        : `${item.varianceMs.toFixed(1)} ms`}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      {renderDriftBadge(item.driftLevel)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Drawer Footer */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/80 bg-surface-secondary/30 px-6 py-3.5">
          <span className="text-xs text-text-muted">
            Showing <strong className="text-text-primary">{filteredRecords.length}</strong> of{' '}
            <strong className="text-text-primary">{records.length}</strong> stored deployments (
            {sortOrder === 'desc' ? 'Newest first' : 'Oldest first'})
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleExportCsv}
              disabled={filteredRecords.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text-primary hover:bg-surface-secondary disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              Export CSV
            </button>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
