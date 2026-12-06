import React from 'react';
import { useParams, Navigate, Link } from 'react-router-dom';
import { PageContainer } from '../components/layout/PageContainer';
import { Card, CardHeader, CardTitle, CardContent } from '../components/ui/Card';
import { useTelemetry } from '../context/TelemetryContext';

export const DimensionPage: React.FC = () => {
  const { dimensionId } = useParams<{ dimensionId: string }>();
  const { telemetry, oScore } = useTelemetry();

  if (!dimensionId) {
    return <Navigate to="/" />;
  }

  if (dimensionId === 'performance') {
    return <Navigate to="/dimensions/performance" replace />;
  }

  if (dimensionId === 'observability') {
    const calculation = telemetry?.calculation;
    const breakdown = [
      { name: 'Metrics coverage', score: calculation ? (calculation.scoreBreakdown.metricsCoverage ?? 0) * 100 : 0 },
      { name: 'Trace propagation', score: calculation ? (calculation.scoreBreakdown.tracePropagation ?? 0) * 100 : 0 },
      { name: 'Log structural integrity', score: calculation ? (calculation.scoreBreakdown.logStructuralIntegrity ?? 0) * 100 : 0 },
      { name: 'Correlation confidence', score: calculation?.verification?.correlationConfidencePct ?? 0 },
    ];
    const weaknesses = calculation?.blindSpotCount
      ? [`${calculation.blindSpotCount} observability blind spot(s) detected.`]
      : ['No blind spots detected by the live observability engine.'];

    return (
      <PageContainer className="space-y-6">
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight text-indigo-400">Observability Maturity</h2>
            <p className="mt-1 text-sm text-text-secondary">Live metrics, logs, and distributed tracing breakdown.</p>
          </div>
          <div className="text-right">
            <div className="text-4xl font-mono font-semibold text-indigo-400">
              {telemetry ? oScore.toFixed(1) : '—'}<span className="text-lg text-text-muted">/100</span>
            </div>
            <div className="mt-1 text-sm font-medium uppercase tracking-widest text-text-secondary">
              {telemetry ? 'Live' : 'No telemetry'}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <Card>
            <CardHeader><CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Metrics Breakdown</CardTitle></CardHeader>
            <CardContent className="space-y-6">
              {breakdown.map((metric) => (
                <div key={metric.name} className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-medium">{metric.name}</span>
                    <span className="text-sm font-mono">{telemetry ? metric.score.toFixed(1) : '—'}</span>
                  </div>
                  <div className="relative h-2 w-full overflow-hidden rounded-full bg-surface-secondary">
                    <div className="h-full flex-1 transition-all duration-500 bg-indigo-400" style={{ width: `${telemetry ? metric.score : 0}%` }} />
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>

          <div className="space-y-6">
            <Card>
              <CardHeader><CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Identified Weaknesses</CardTitle></CardHeader>
              <CardContent>
                <ul className="space-y-3">
                  {weaknesses.map((weakness) => (
                    <li key={weakness} className="flex items-start gap-3 p-3 rounded-md bg-brand-fault/10 border border-brand-fault/20">
                      <span className="w-1.5 h-1.5 rounded-full bg-brand-fault mt-2 flex-shrink-0" />
                      <span className="text-sm text-text-primary leading-relaxed">{weakness}</span>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Evidence Sources</CardTitle></CardHeader>
              <CardContent className="text-sm text-text-muted">
                Prometheus, Loki, and Jaeger live telemetry collected through the observability engine.
              </CardContent>
            </Card>
          </div>
        </div>
      </PageContainer>
    );
  }

  const livePage = dimensionId === 'cicd'
    ? { name: 'CI/CD', path: '/dimensions/cicd', description: 'Pipeline, architecture, and delivery telemetry.' }
    : dimensionId === 'fault-tolerance'
      ? { name: 'Fault Tolerance', path: '/dimensions/fault-tolerance/chaos', description: 'Chaos experiments, availability, and resilience telemetry.' }
      : null;

  if (!livePage) {
    return <Navigate to="/" />;
  }

  return (
    <PageContainer className="space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">{livePage.name} Maturity</h2>
          <p className="text-sm text-text-secondary mt-1">{livePage.description}</p>
        </div>
      </div>
      <Card>
        <CardHeader><CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Live Dimension Dashboard</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-text-secondary">This dimension has a dedicated live dashboard. Open it to view backend data and calculations.</p>
          <Link to={livePage.path} className="inline-flex rounded-md border border-brand-primary/40 px-3 py-2 text-sm text-brand-primary hover:bg-brand-primary/10">
            Open live {livePage.name} dashboard
          </Link>
        </CardContent>
      </Card>
    </PageContainer>
  );
};
