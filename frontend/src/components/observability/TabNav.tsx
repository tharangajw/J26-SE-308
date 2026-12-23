// Navigation for the Observability detail, CCI, RCA, remediation, and calculation views.
import { Activity, Database, Radio, Server, ShieldAlert } from 'lucide-react';

const TABS = [
  { id: 'overview', label: 'Overview', step: 'ALL', icon: Activity },
  { id: 'metrics', label: 'Metrics', step: '1A', weight: '35.3%', icon: Database },
  { id: 'traces', label: 'Traces', step: '1B', weight: '35.3%', icon: Radio },
  { id: 'logs', label: 'Logs', step: '1C', weight: '29.4%', icon: Server },
  { id: 'chaos', label: 'Chaos Lab', step: 'LAB', icon: ShieldAlert },
];

interface Props { activeTab: string; onTabChange: (id: string) => void; }

export default function TabNav({ activeTab, onTabChange }: Props) {
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-surface p-2 shadow-sm">
      {TABS.map((tab) => {
        const Icon = tab.icon;
        const active = activeTab === tab.id;
        return (
          <button
            key={tab.id}
            id={`obs-tab-${tab.id}`}
            type="button"
            onClick={() => onTabChange(tab.id)}
            aria-selected={active}
            className={`inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition-all ${
              active
                ? 'border-brand-obs/50 bg-brand-obs/10 text-brand-obs shadow-sm'
                : 'border-border/60 bg-surface-secondary/40 text-text-secondary hover:border-brand-obs/30 hover:bg-surface-secondary/70 hover:text-text-primary'
            }`}
          >
            <span
              className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                active ? 'bg-brand-obs/20 text-brand-obs' : 'bg-surface text-text-muted'
              }`}
            >
              {tab.step}
            </span>
            <Icon className="h-3.5 w-3.5" />
            <span>{tab.label}</span>
            {tab.weight && (
              <span className="rounded-full border border-border/60 bg-surface px-1.5 py-0.5 font-mono text-[10px] text-text-muted">
                {tab.weight}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
