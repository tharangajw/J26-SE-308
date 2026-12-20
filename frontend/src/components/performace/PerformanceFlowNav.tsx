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
  shortTitle: string;
  path: string;
  weightBadge?: string;
  icon: React.ReactNode;
}

export const PERFORMANCE_PIPELINE_STEPS: StepDefinition[] = [
  {
    id: 'pscore',
    shortTitle: 'Overview',
    path: '/dimensions/performance',
    icon: <Zap className="h-3.5 w-3.5" />,
  },
  {
    id: 'drift',
    shortTitle: 'Speed Trends',
    path: '/dimensions/performance/drift',
    weightBadge: '4% OP',
    icon: <TrendingUp className="h-3.5 w-3.5" />,
  },
  {
    id: 'fanout',
    shortTitle: 'Service Connections',
    path: '/dimensions/performance/fanout',
    weightBadge: '3% OP',
    icon: <GitMerge className="h-3.5 w-3.5" />,
  },
  {
    id: 'anomaly',
    shortTitle: 'Unusual Activity',
    path: '/dimensions/performance/anomaly',
    weightBadge: '3% OP',
    icon: <ShieldAlert className="h-3.5 w-3.5" />,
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
    <div className="rounded-[24px] border border-white/[0.08] bg-[#101520]/90 px-5 py-4 sm:px-7 sm:py-5 shadow-[0_12px_36px_-18px_rgba(0,0,0,0.65)] backdrop-blur-md space-y-4">
      {/* Top Editorial Navigation Row */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-2">
          {PERFORMANCE_PIPELINE_STEPS.map((step) => {
            const isCurrent = step.id === currentStep;

            return (
              <Link
                key={step.id}
                to={step.path}
                className={`relative inline-flex items-center gap-2 rounded-full px-4 py-2 text-[13px] font-medium transition-all duration-200 ${
                  isCurrent
                    ? 'bg-[#2563EB]/18 text-white border border-[#60A5FA]/40 shadow-[0_4px_18px_-6px_rgba(37,99,235,0.55)]'
                    : 'border border-transparent text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100'
                }`}
              >
                <span className={isCurrent ? 'text-[#60A5FA]' : 'text-zinc-500'}>
                  {step.icon}
                </span>
                <span>{step.shortTitle}</span>
                {step.weightBadge && (
                  <span
                    className={`hidden sm:inline font-mono text-[10px] ${
                      isCurrent ? 'text-[#93C5FD]' : 'text-zinc-500'
                    }`}
                  >
                    {step.weightBadge}
                  </span>
                )}
              </Link>
            );
          })}
        </div>

        <Link
          to="/dimensions/performance/calculation"
          className="perf-pill-secondary px-4 py-2 text-xs"
          title="View Mathematical Calculation Logic & Worked Examples"
        >
          <Calculator className="h-3.5 w-3.5 text-[#F5C451]" />
          <span>Calculation Logic</span>
        </Link>
      </div>

      {/* Shared Active Microservice Selector Bar */}
      {(services.length > 0 || onSelectService || rightSlot) && (
        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/[0.07] pt-4">
          {onSelectService ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-1.5 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-zinc-500">
                <Server className="h-3.5 w-3.5 text-[#60A5FA]" /> Service
              </span>
              {displayServices.length === 0 ? (
                <span className="text-xs text-zinc-500">Discovering services...</span>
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
                      className={`rounded-full border px-3.5 py-1.5 font-mono text-xs transition-all duration-200 ${
                        isSelected
                          ? 'border-[#F5C451]/60 bg-[#F5C451] text-[#090B0F] font-semibold shadow-[0_4px_16px_-4px_rgba(245,196,81,0.5)]'
                          : 'border-white/[0.09] bg-white/[0.025] text-zinc-300 hover:border-[#60A5FA]/40 hover:bg-white/[0.05] hover:text-white'
                      }`}
                    >
                      {svcId}
                    </button>
                  );
                })
              )}
            </div>
          ) : (
            <div className="flex items-center gap-2.5 text-xs text-zinc-400">
              <Server className="h-3.5 w-3.5 text-[#60A5FA]" />
              <span>
                Services:{' '}
                <strong className="font-mono text-zinc-100">
                  {services.length > 0 ? services.join(', ') : 'All Discovered Microservices'}
                </strong>
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2.5">
            {onSelectService && (
              <form
                onSubmit={handleAddSubmit}
                className="flex items-center rounded-full border border-white/[0.1] bg-[#090B0F]/80 p-1 pl-3.5 focus-within:border-[#60A5FA]/50 transition-colors"
              >
                <input
                  type="text"
                  value={customSvcInput}
                  onChange={(e) => setCustomSvcInput(e.target.value)}
                  placeholder="Add service..."
                  className="w-32 sm:w-36 bg-transparent font-mono text-xs text-zinc-100 placeholder:text-zinc-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={!customSvcInput.trim()}
                  className="inline-flex items-center gap-1 rounded-full bg-[#2563EB] px-3 py-1 text-[11px] font-semibold text-white hover:bg-[#F5C451] hover:text-[#090B0F] transition-colors disabled:opacity-35"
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
    <div className="mt-10 flex flex-wrap items-center justify-between gap-4 rounded-[24px] border border-white/[0.08] bg-[#101520]/80 px-6 py-5 sm:px-8">
      <div>
        {prevStep ? (
          <Link
            to={prevStep.path}
            className="perf-pill-secondary px-5 py-2.5 text-xs"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>{prevStep.shortTitle}</span>
          </Link>
        ) : (
          <div className="flex items-center gap-2.5 text-xs text-zinc-500">
            <span className="h-2 w-2 rounded-full bg-[#F5C451]" />
            <span className="font-medium tracking-wide">Performance &amp; Scalability · Step 1 of 4</span>
          </div>
        )}
      </div>

      <div>
        {nextStep ? (
          <Link
            to={nextStep.path}
            className="perf-pill-primary px-6 py-2.5 text-xs"
          >
            <span>Next: {nextStep.shortTitle}</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        ) : (
          <Link
            to="/dimensions/performance"
            className="perf-pill-primary px-6 py-2.5 text-xs"
          >
            <span>Back to Overview</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>
    </div>
  );
};
