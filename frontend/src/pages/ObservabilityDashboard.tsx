import {
  Activity,
  ArrowRight,
  Database,
  Eye,
  Radio,
  Server,
  ServerOff,
  TriangleAlert,
} from 'lucide-react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Link } from 'react-router-dom';
import { useTelemetry } from '../context/TelemetryContext';
import { PageContainer } from '../components/layout/PageContainer';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/Card';
import KubernetesDiscoveryPanel from '../components/resilience/KubernetesDiscoveryPanel';

const formatMetric = (value: number | null | undefined, suffix = '') =>
  typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(1)}${suffix}` : '—';

export const ObservabilityDashboard = () => {
  const { telemetry, oScore, cciIndex, history } = useTelemetry();
  const chartData = history.map((record) => ({
    time: new Date(record.date).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    oscore: record.oscore,
    cci: record.cci,
  }));
  const sources = telemetry?.sources;
  const availability = telemetry?.availability;
  const offlineBackends = [
    sources && !sources.prometheus ? 'Prometheus' : null,
    sources && !sources.jaeger ? 'Jaeger' : null,
    sources && !sources.loki ? 'Loki' : null,
  ].filter(Boolean) as string[];
  const anyLive = Boolean(sources?.prometheus || sources?.jaeger || sources?.loki);
  const maturityLabel = !telemetry ? 'Waiting' : oScore >= 80 ? 'Proactive' : oScore >= 50 ? 'Intermediate' : 'Reactive';
  const verificationPct = (telemetry?.calculation as { verification?: { verificationPercentage?: number } } | undefined)
    ?.verification?.verificationPercentage;

  const pillars = [
    { key: 'prometheus', label: 'Metrics', provider: 'Prometheus', weight: 35.3, connected: sources?.prometheus, hasData: availability?.metrics, icon: Database, color: '#fb923c', barClass: 'bg-orange-400' },
    { key: 'jaeger', label: 'Traces', provider: 'Jaeger', weight: 35.3, connected: sources?.jaeger, hasData: availability?.traces, icon: Radio, color: '#818cf8', barClass: 'bg-indigo-400' },
    { key: 'loki', label: 'Logs', provider: 'Loki', weight: 29.4, connected: sources?.loki, hasData: availability?.logs, icon: Server, color: '#22d3ee', barClass: 'bg-cyan-400' },
  ];

  return (
    <PageContainer className="space-y-6">
      {/* Backend Disconnected Alert Banner (CI/CD pattern) */}
      {offlineBackends.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs">
          <ServerOff className="h-5 w-5 shrink-0 text-rose-400" />
          <div className="flex-1">
            <span className="font-bold text-rose-300">
              {offlineBackends.join(', ')} {offlineBackends.length === 1 ? 'backend is' : 'backends are'} unreachable
            </span>
            <p className="mt-0.5 text-text-secondary">
              O-Score and CCI correlation will apply blind-spot penalties until all three telemetry pillars are connected.
            </p>
          </div>
          <Link
            to="/dimensions/observability/detail"
            className="rounded-lg bg-rose-500/20 px-3 py-1.5 font-medium text-rose-300 transition-colors hover:bg-rose-500/30"
          >
            Inspect Explorer
          </Link>
        </div>
      )}

      {/* Top Header Banner (CI/CD pattern) */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border bg-surface p-5 shadow-sm lg:flex-nowrap">
        <div className="flex items-center gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-brand-obs/20 bg-brand-obs/10 shadow-[0_0_20px_rgba(16,185,129,0.15)]">
            <Eye className="h-6 w-6 text-brand-obs" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold tracking-wide text-text-primary">Observability Engine</h1>
              <span className="rounded-full border border-brand-obs/30 bg-brand-obs/10 px-2.5 py-0.5 font-mono text-xs text-brand-obs">
                O-Score Pipeline
              </span>
            </div>
            <p className="mt-1 text-xs text-text-secondary">
              Cross-Pillar Correlation across Prometheus Metrics, Jaeger Traces &amp; Loki Logs
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className={`flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold ${
            anyLive
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-400'
          }`}>
            <span className={`h-2 w-2 rounded-full ${anyLive ? 'animate-pulse bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]' : 'bg-rose-400'}`} />
            <span>{anyLive ? 'Listening' : 'Offline'}</span>
          </div>
          <Link
            to="/dimensions/observability/detail"
            className="inline-flex items-center gap-1.5 rounded-lg border border-brand-obs/40 bg-brand-obs/10 px-3 py-1.5 text-xs font-semibold text-brand-obs transition-colors hover:bg-brand-obs/20"
          >
            Open Telemetry Explorer
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {/* Hero O-Score & KPI Summary Card (Performance pattern) */}
      <div className="rounded-xl border border-brand-obs/25 bg-surface p-5 shadow-sm">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-center">
          <div className="flex min-w-[164px] flex-col items-center justify-center rounded-xl border border-brand-obs/30 bg-surface-secondary/30 px-6 py-4">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-text-muted">O-Score</span>
            <span className="mt-1 font-mono text-4xl font-bold text-brand-obs">
              {telemetry ? oScore.toFixed(1) : '—'}
            </span>
            <span className="mt-1 rounded-full border border-brand-obs/30 bg-brand-obs/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-brand-obs">
              {maturityLabel}
            </span>
          </div>

          <div className="grid flex-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Link
              to="/dimensions/observability/cci-audit"
              className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5 transition-all hover:border-cyan-400/40 hover:bg-surface-secondary/40"
            >
              <p className="text-[11px] font-semibold uppercase tracking-wider text-text-muted">CCI Index</p>
              <p className="mt-1.5 font-mono text-2xl font-bold text-cyan-300">
                {telemetry ? `${cciIndex}%` : '—'}
              </p>
              <p className="mt-0.5 text-[11px] text-text-secondary">Correlated observed events</p>
            </Link>

            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5 transition-all hover:border-amber-400/40">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-text-muted">Blind Spots</p>
              <p className="mt-1.5 flex items-center gap-2 font-mono text-2xl font-bold text-amber-300">
                {telemetry?.calculation.blindSpotCount ?? '—'}
                {(telemetry?.calculation.blindSpotCount ?? 0) > 0 && <TriangleAlert size={16} />}
              </p>
              <p className="mt-0.5 text-[11px] text-text-secondary">Penalty −2 pts each (cap 15)</p>
            </div>

            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5 transition-all hover:border-brand-obs/40">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-text-muted">p95 Latency</p>
              <p className="mt-1.5 font-mono text-2xl font-bold text-text-primary">
                {formatMetric(telemetry?.metrics.p95Latency, ' ms')}
              </p>
              <p className="mt-0.5 text-[11px] text-text-secondary">From active histogram</p>
            </div>

            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5 transition-all hover:border-emerald-400/40">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-text-muted">Verification</p>
              <p className="mt-1.5 font-mono text-2xl font-bold text-emerald-400">
                {typeof verificationPct === 'number' ? `${verificationPct.toFixed(0)}%` : '—'}
              </p>
              <p className="mt-0.5 text-[11px] text-text-secondary">{telemetry?.calculation.status ?? 'Waiting'}</p>
            </div>
          </div>
        </div>
      </div>

      {/* AHP-Weighted Pillar Cards with Progress Bars (Performance pattern) */}
      <div className="grid gap-4 md:grid-cols-3">
        {pillars.map(({ key, label, provider, weight, connected, hasData, icon: Icon, color, barClass }) => {
          const pct = connected ? (hasData ? 100 : 35) : 0;
          return (
            <Card key={key} className="rounded-xl border border-border bg-surface-secondary/15 transition-all hover:border-brand-obs/40">
              <CardContent className="space-y-3 p-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-border/60 bg-surface">
                      <Icon size={16} style={{ color }} />
                    </div>
                    <div>
                      <p className="text-sm font-semibold text-text-primary">{label}</p>
                      <p className="text-[11px] text-text-muted">{provider} · AHP {weight}%</p>
                    </div>
                  </div>
                  <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                    connected
                      ? hasData
                        ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
                        : 'border-amber-500/30 bg-amber-500/10 text-amber-300'
                      : 'border-rose-500/30 bg-rose-500/10 text-rose-400'
                  }`}>
                    {connected ? (hasData ? 'Live data' : 'No data') : 'Unavailable'}
                  </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-secondary">
                  <div className={`h-full rounded-full transition-all duration-500 ${barClass}`} style={{ width: `${pct}%` }} />
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <Card className="rounded-xl border border-border bg-surface shadow-sm">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-sm uppercase tracking-wider text-text-secondary">
            <Activity className="h-4 w-4 text-brand-obs" /> Live score history
          </CardTitle>
        </CardHeader>
        <CardContent>
          {chartData.length ? (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#252C35" vertical={false} />
                  <XAxis dataKey="time" stroke="#5E6875" fontSize={11} />
                  <YAxis domain={[0, 100]} stroke="#5E6875" fontSize={11} />
                  <RechartsTooltip contentStyle={{ background: '#10141A', border: '1px solid #252C35', borderRadius: 8 }} />
                  <Line type="monotone" dataKey="oscore" name="O-Score" stroke="#10B981" strokeWidth={2} dot={false} isAnimationActive={false} />
                  <Line type="monotone" dataKey="cci" name="CCI" stroke="#22d3ee" strokeWidth={2} dot={false} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="py-12 text-center text-sm text-text-muted">
              No live score history has been collected yet.
            </p>
          )}
        </CardContent>
      </Card>

      <KubernetesDiscoveryPanel />
    </PageContainer>
  );
};
