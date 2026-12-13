import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  TrendingUp,
  GitMerge,
  ShieldAlert,
  Zap,
  ArrowRight,
  ArrowLeft,
  Server,
  Plus,
  Calculator
} from 'lucide-react';
import { TelemetryService } from '../../services/telemetry';

export type PerformanceStepId =
  | 'drift'
  | 'fanout'
  | 'anomaly'
  | 'pscore';

interface StepDefinition {
  id: PerformanceStepId;
  stepBadge: string;
  shortTitle: string;
  path: string;
  weightBadge?: string;
  icon: React.ReactNode;
}

export const PERFORMANCE_PIPELINE_STEPS: StepDefinition[] = [
  {
    id: 'drift',
    stepBadge: '1A',
    shortTitle: 'Latency Drift',
    path: '/dimensions/performance/drift',
    weightBadge: '40%',
    icon: <TrendingUp className="h-3.5 w-3.5" />,
  },
  {
    id: 'fanout',
    stepBadge: '1B',
    shortTitle: 'Call-Tree Fan-Out',
    path: '/dimensions/performance/fanout',
    weightBadge: '40%',
    icon: <GitMerge className="h-3.5 w-3.5" />,
  },
  {
    id: 'anomaly',
    stepBadge: '1C',
    shortTitle: 'ML Anomaly',
    path: '/dimensions/performance/anomaly',
    weightBadge: '20%',
    icon: <ShieldAlert className="h-3.5 w-3.5" />,
  },
  {
    id: 'pscore',
    stepBadge: '2',
    shortTitle: 'Composite P-Score',
    path: '/dimensions/performance',
    icon: <Zap className="h-3.5 w-3.5" />,
  },
];

interface PerformanceFlowHeaderProps {
  currentStep: PerformanceStepId;
  services?: string[];
  selectedService?: string | null;
  onSelectService?: (serviceId: string) => void;
  onAddService?: (serviceId: string) => void;
  rightSlot?: React.ReactNode;
}

export const PerformanceFlowHeader: React.FC<PerformanceFlowHeaderProps> = ({
  currentStep,
  services = [],
  selectedService,
  onSelectService,
  onAddService,
  rightSlot,
}) => {
  const [customSvcInput, setCustomSvcInput] = useState('');
  const currentIdx = PERFORMANCE_PIPELINE_STEPS.findIndex((s) => s.id === currentStep);

  const displayServices = React.useMemo(() => {
    const list = [...services];
    if (selectedService && !list.includes(selectedService)) {
      list.push(selectedService);
    }
    const storedCollected = TelemetryService.getCollectedServices();
    storedCollected.forEach((s) => {
      if (!list.includes(s)) list.push(s);
    });
    return list;
  }, [services, selectedService]);

  const handleAddSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = customSvcInput.trim();
    if (!trimmed) return;
    TelemetryService.setActiveService(trimmed);
    if (onAddService) {
      onAddService(trimmed);
    } else if (onSelectService) {
      onSelectService(trimmed);
    }
    setCustomSvcInput('');
  };

  return (
    <div className="rounded-xl border border-border bg-surface/90 p-3 shadow-sm space-y-2.5">
      {/* Compact Step Navigation Row */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {PERFORMANCE_PIPELINE_STEPS.map((step, idx) => {
            const isCurrent = step.id === currentStep;
            const isPast = idx < currentIdx;

            return (
              <Link
                key={step.id}
                to={step.path}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-all ${
                  isCurrent
                    ? 'border-brand-perf bg-brand-perf/15 text-text-primary font-semibold shadow-sm'
                    : isPast
                    ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-400 hover:bg-emerald-500/10'
                    : 'border-border/80 bg-surface-secondary/30 text-text-secondary hover:border-border hover:text-text-primary'
                }`}
              >
                <span className={isCurrent ? 'text-brand-perf' : isPast ? 'text-emerald-400' : 'text-text-muted'}>
                  {step.icon}
                </span>
                <span className="font-mono text-[10px] opacity-75">{step.stepBadge}</span>
                <span>{step.shortTitle}</span>
                {step.weightBadge && (
                  <span className="hidden sm:inline font-mono text-[10px] text-text-muted">
                    ({step.weightBadge})
                  </span>
                )}
              </Link>
            );
          })}
        </div>

        <Link
          to="/dimensions/performance/calculation"
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-secondary/40 hover:bg-surface-secondary px-2.5 py-1.5 text-xs font-medium text-text-secondary hover:text-text-primary transition-colors"
          title="View Mathematical Calculation Logic & Worked Examples"
        >
          <Calculator className="h-3.5 w-3.5 text-brand-perf" />
          <span>Calculation Logic</span>
        </Link>
      </div>

      {/* Shared Active Microservice Selector Bar */}
      {(services.length > 0 || onSelectService || rightSlot) && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-2.5">
          {onSelectService ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 flex items-center gap-1.5 text-xs font-medium text-text-muted">
                <Server className="h-3.5 w-3.5 text-brand-perf" /> Microservice:
              </span>
              {displayServices.length === 0 ? (
                <span className="text-xs text-text-muted">Discovering services...</span>
              ) : (
                displayServices.map((svcId) => {
                  const isSelected = selectedService === svcId;
                  return (
                    <button
                      key={svcId}
                      type="button"
                      onClick={() => {
                        TelemetryService.setActiveService(svcId);
                        onSelectService(svcId);
                      }}
                      className={`rounded-md border px-2.5 py-1 font-mono text-xs transition-all ${
                        isSelected
                          ? 'border-brand-perf bg-brand-perf text-slate-950 font-semibold shadow-sm'
                          : 'border-border bg-surface-secondary/40 text-text-secondary hover:border-brand-perf/40 hover:text-text-primary'
                      }`}
                    >
                      {svcId}
                    </button>
                  );
                })
              )}
            </div>
          ) : (
            <div className="flex items-center gap-2 text-xs text-text-secondary">
              <Server className="h-3.5 w-3.5 text-brand-perf" />
              <span>
                Services:{' '}
                <strong className="font-mono text-text-primary">
                  {services.length > 0 ? services.join(', ') : 'All Discovered Microservices'}
                </strong>
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {onSelectService && (
              <form onSubmit={handleAddSubmit} className="flex items-center gap-1.5">
                <input
                  type="text"
                  value={customSvcInput}
                  onChange={(e) => setCustomSvcInput(e.target.value)}
                  placeholder="Add service..."
                  className="w-36 rounded-md border border-border bg-background px-2.5 py-1 font-mono text-xs text-text-primary placeholder:text-text-muted focus:border-brand-perf focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={!customSvcInput.trim()}
                  className="inline-flex items-center gap-1 rounded-md border border-brand-perf/40 bg-brand-perf/15 px-2.5 py-1 text-xs font-medium text-brand-perf hover:bg-brand-perf/25 disabled:opacity-40"
                >
                  <Plus className="h-3 w-3" /> Add
                </button>
              </form>
            )}
            {rightSlot}
          </div>
        </div>
      )}
    </div>
  );
};

interface PerformanceStepFooterProps {
  currentStep: PerformanceStepId;
}

export const PerformanceStepFooter: React.FC<PerformanceStepFooterProps> = ({ currentStep }) => {
  const currentIdx = PERFORMANCE_PIPELINE_STEPS.findIndex((s) => s.id === currentStep);
  const prevStep = currentIdx > 0 ? PERFORMANCE_PIPELINE_STEPS[currentIdx - 1] : null;
  const nextStep =
    currentIdx < PERFORMANCE_PIPELINE_STEPS.length - 1
      ? PERFORMANCE_PIPELINE_STEPS[currentIdx + 1]
      : null;

  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface-secondary/20 px-4 py-3">
      <div>
        {prevStep ? (
          <Link
            to={prevStep.path}
            className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text-secondary hover:text-text-primary transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>
              {prevStep.stepBadge}: {prevStep.shortTitle}
            </span>
          </Link>
        ) : (
          <span className="text-xs font-medium text-text-muted">
            Step 1A of 4 · Performance Pipeline
          </span>
        )}
      </div>

      <div>
        {nextStep ? (
          <Link
            to={nextStep.path}
            className="inline-flex items-center gap-2 rounded-lg bg-brand-perf px-3.5 py-1.5 text-xs font-semibold text-slate-950 shadow-sm hover:opacity-90 transition-opacity"
          >
            <span>
              Next: {nextStep.stepBadge} ({nextStep.shortTitle})
            </span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        ) : (
          <Link
            to="/dimensions/performance/drift"
            className="inline-flex items-center gap-2 rounded-lg border border-brand-perf/40 bg-brand-perf/10 px-3.5 py-1.5 text-xs font-semibold text-brand-perf hover:bg-brand-perf/20 transition-colors"
          >
            <span>Back to Step 1A: Latency Drift</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>
    </div>
  );
};
