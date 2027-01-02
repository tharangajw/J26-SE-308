import React, { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Activity,
  ArrowDownRight,
  ChevronDown,
  Cpu,
  GitBranch,
  Layers,
  Maximize2,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
  Zap
} from 'lucide-react';

interface TreeLeaf {
  id: string;
  code: string;
  name: string;
  weight: string;
  localWeight: string;
  accentText: string;
  formula: string;
  sectionAnchor: string;
  icon: React.ReactNode;
}

const PERF_LEAVES: TreeLeaf[] = [
  {
    id: 'p-drift',
    code: 'P1',
    name: 'Latency Drift',
    weight: '4%',
    localWeight: '26.7% of P',
    accentText: 'text-[#60A5FA]',
    formula: 'P_drift = clamp((P95_live ÷ P95_base) − 1, 0, 1)',
    sectionAnchor: 'phase-drift',
    icon: <TrendingUp className="h-3.5 w-3.5" />
  },
  {
    id: 'p-fanout',
    code: 'P2',
    name: 'Call-Tree Fan-Out',
    weight: '3%',
    localWeight: '20.0% of P',
    accentText: 'text-[#FB923C]',
    formula: 'P_fanout = min(1, 0.15·F + 0.10·(D−1) + P_seq) × α',
    sectionAnchor: 'phase-fanout',
    icon: <GitBranch className="h-3.5 w-3.5" />
  },
  {
    id: 'p-throughput',
    code: 'P3',
    name: 'Throughput Efficiency',
    weight: '3%',
    localWeight: '20.0% of P',
    accentText: 'text-emerald-400',
    formula: 'P_thru = clamp((RPS_base − RPS_ok) ÷ RPS_base, 0, 1)',
    sectionAnchor: 'phase-throughput',
    icon: <Activity className="h-3.5 w-3.5" />
  },
  {
    id: 'p-resource',
    code: 'P4',
    name: 'Resource Efficiency',
    weight: '2%',
    localWeight: '13.3% of P',
    accentText: 'text-violet-400',
    formula: 'P_res = 0.5·P_util(CPU, RAM) + 0.5·P_cost(per RPS)',
    sectionAnchor: 'phase-resource',
    icon: <Cpu className="h-3.5 w-3.5" />
  },
  {
    id: 'p-anomaly',
    code: 'P5',
    name: 'ML Anomaly Detection',
    weight: '3%',
    localWeight: '20.0% of P',
    accentText: 'text-[#F5C451]',
    formula: 'P_anom = (uptime < 90s) ? 0 : clamp(0.25 − 3.5·d(x), 0, 1)',
    sectionAnchor: 'phase-anomaly',
    icon: <ShieldAlert className="h-3.5 w-3.5" />
  }
];

const SCALE_LEAVES: TreeLeaf[] = [
  {
    id: 's-resp',
    code: 'S1',
    name: 'Scaling Responsiveness',
    weight: '7%',
    localWeight: '35.0% of S',
    accentText: 'text-sky-400',
    formula: 'P_resp = max(LagPenalty(15s→90s), ReactionStall, NoHpaPenalty)',
    sectionAnchor: 'phase-scalability',
    icon: <Zap className="h-3.5 w-3.5" />
  },
  {
    id: 's-elast',
    code: 'S2',
    name: 'Resource Elasticity',
    weight: '6%',
    localWeight: '30.0% of S',
    accentText: 'text-cyan-400',
    formula: 'P_elast = max(0.65·PropGap + 0.35·Headroom, StaticPenalty)',
    sectionAnchor: 'phase-scalability',
    icon: <Maximize2 className="h-3.5 w-3.5" />
  },
  {
    id: 's-stab',
    code: 'S3',
    name: 'Scaling Stability',
    weight: '7%',
    localWeight: '35.0% of S',
    accentText: 'text-indigo-400',
    formula: 'P_stab = max(Flapping, 0.65·Flap + 0.35·Churn, UnverifiedStatic)',
    sectionAnchor: 'phase-scalability',
    icon: <ShieldCheck className="h-3.5 w-3.5" />
  }
];

export const ScoreCalculationTree: React.FC = () => {
  const [openBranch, setOpenBranch] = useState<{
    performance: boolean;
    scalability: boolean;
  }>({
    performance: false,
    scalability: false
  });
  const [selectedLeafId, setSelectedLeafId] = useState<string | null>(null);

  const allOpen = openBranch.performance && openBranch.scalability;

  const toggleAll = () => {
    const next = !allOpen;
    setOpenBranch({ performance: next, scalability: next });
    if (!next) setSelectedLeafId(null);
  };

  const scrollToSection = (anchor: string) => {
    document.getElementById(anchor)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  const renderLeaves = (leaves: TreeLeaf[], branchColor: 'perf' | 'scale') => {
    const trunkGradient =
      branchColor === 'perf'
        ? 'from-[#FB923C]/70 to-[#FB923C]/10'
        : 'from-sky-400/70 to-sky-400/10';
    const stubBorder =
      branchColor === 'perf' ? 'border-[#FB923C]/45' : 'border-sky-400/45';
    const activeRing =
      branchColor === 'perf'
        ? 'border-[#FB923C]/45 bg-[#FB923C]/[0.06]'
        : 'border-sky-400/45 bg-sky-400/[0.06]';

    return (
      <div className="relative pl-6 pt-3 space-y-2">
        <div className={`absolute left-3 top-0 bottom-5 w-0.5 rounded-full bg-gradient-to-b ${trunkGradient}`} />
        {leaves.map((leaf, idx) => {
          const isSelected = selectedLeafId === leaf.id;
          return (
            <motion.div
              key={leaf.id}
              initial={{ opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: idx * 0.04, duration: 0.2 }}
              className="relative"
            >
              <div
                className={`absolute -left-3 top-5 w-3 h-2.5 border-l-2 border-b-2 ${stubBorder} rounded-bl-md -translate-y-2.5 pointer-events-none`}
              />
              <div
                className={`rounded-xl border transition-colors ${
                  isSelected
                    ? activeRing
                    : 'border-white/[0.08] bg-[#0F141F]/80 hover:border-white/[0.18]'
                }`}
              >
                <button
                  type="button"
                  onClick={() => setSelectedLeafId(isSelected ? null : leaf.id)}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between gap-3 text-left cursor-pointer"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className={leaf.accentText}>{leaf.icon}</span>
                    <span className={`font-mono text-[11px] font-bold ${leaf.accentText}`}>
                      {leaf.code}
                    </span>
                    <span className="text-sm font-medium text-zinc-100 truncate">
                      {leaf.name}
                    </span>
                  </div>

                  <span className={`font-mono text-xs font-bold shrink-0 ${leaf.accentText}`}>
                    {leaf.weight}
                  </span>
                </button>

                <AnimatePresence initial={false}>
                  {isSelected && (
                    <motion.div
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: 'auto' }}
                      exit={{ opacity: 0, height: 0 }}
                      transition={{ duration: 0.18 }}
                      className="overflow-hidden"
                    >
                      <div className="px-3.5 pb-3 pt-2 border-t border-white/[0.06] font-mono text-[11px] space-y-1.5">
                        <div className="text-zinc-200">{leaf.formula}</div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-zinc-400">{leaf.localWeight}</span>
                          <button
                            type="button"
                            onClick={() => scrollToSection(leaf.sectionAnchor)}
                            className="inline-flex items-center gap-0.5 text-zinc-400 hover:text-zinc-100 transition-colors cursor-pointer shrink-0"
                          >
                            Details <ArrowDownRight className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            </motion.div>
          );
        })}
      </div>
    );
  };

  return (
    <section className="perf-shell p-6 sm:p-8 space-y-6">
      {/* Minimal Header */}
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="perf-eyebrow text-emerald-400">Score Breakdown Tree</span>
          <h2 className="text-lg sm:text-xl font-medium text-zinc-100 mt-0.5">
            Click a branch to explore its components
          </h2>
        </div>

        <button
          type="button"
          onClick={toggleAll}
          className="perf-pill-secondary px-3.5 py-1.5 text-xs cursor-pointer"
        >
          {allOpen ? 'Collapse All' : 'Expand All'}
        </button>
      </div>

      {/* Tree Layout */}
      <div className="relative z-10 flex flex-col items-center">
        {/* Root Node */}
        <div className="w-full max-w-md rounded-2xl border border-emerald-400/35 bg-gradient-to-b from-emerald-500/[0.1] to-[#0D121C] px-5 py-4 flex items-center justify-between gap-4 shadow-[0_12px_36px_-16px_rgba(16,185,129,0.4)]">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-emerald-400/30 bg-emerald-500/15 text-emerald-300">
              <Layers className="h-5 w-5" />
            </div>
            <div>
              <div className="text-sm font-semibold text-zinc-100">Operational Performance</div>
              <div className="font-mono text-[11px] text-zinc-400">Performance + Scalability</div>
            </div>
          </div>

          <span className="font-mono text-2xl font-bold text-emerald-400">35%</span>
        </div>

        {/* Clean Curved Connectors (Desktop) */}
        <div className="hidden md:block w-full max-w-3xl h-12 pointer-events-none select-none">
          <svg viewBox="0 0 800 48" className="w-full h-full overflow-visible" preserveAspectRatio="none">
            <path
              d="M 400 0 C 400 24, 200 20, 200 48"
              fill="none"
              stroke={openBranch.performance ? '#FB923C' : 'rgba(148,163,184,0.28)'}
              strokeWidth={openBranch.performance ? 2.2 : 1.5}
              className="transition-all duration-300"
            />
            <path
              d="M 400 0 C 400 24, 600 20, 600 48"
              fill="none"
              stroke={openBranch.scalability ? '#38BDF8' : 'rgba(148,163,184,0.28)'}
              strokeWidth={openBranch.scalability ? 2.2 : 1.5}
              className="transition-all duration-300"
            />
            <circle cx="400" cy="2" r="3.5" fill="#34D399" />
            <circle cx="200" cy="46" r="3.5" fill={openBranch.performance ? '#FB923C' : '#475569'} />
            <circle cx="600" cy="46" r="3.5" fill={openBranch.scalability ? '#38BDF8' : '#475569'} />
          </svg>
        </div>

        {/* Mobile connector */}
        <div className="md:hidden h-5 w-px bg-white/15" />

        {/* Two Pillar Branches */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5 w-full max-w-4xl items-start">
          {/* Performance Branch */}
          <div>
            <button
              type="button"
              onClick={() =>
                setOpenBranch((prev) => ({ ...prev, performance: !prev.performance }))
              }
              aria-expanded={openBranch.performance}
              className={`w-full rounded-2xl border px-5 py-4 flex items-center justify-between gap-3 text-left transition-all cursor-pointer ${
                openBranch.performance
                  ? 'border-[#FB923C]/50 bg-[#FB923C]/[0.09]'
                  : 'border-[#FB923C]/25 bg-[#121722] hover:border-[#FB923C]/45'
              }`}
            >
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#FB923C]/30 bg-[#FB923C]/15 text-[#FB923C]">
                  <Activity className="h-4 w-4" />
                </div>
                <div>
                  <div className="text-sm font-semibold text-zinc-100">Performance (P-Score)</div>
                  <div className="font-mono text-[11px] text-zinc-400">5 components</div>
                </div>
              </div>

              <div className="flex items-center gap-3">
                <span className="font-mono text-xl font-bold text-[#FB923C]">15%</span>
                <ChevronDown
                  className={`h-4 w-4 text-[#FB923C] transition-transform duration-200 ${
                    openBranch.performance ? 'rotate-180' : ''
                  }`}
                />
              </div>
            </button>

            <AnimatePresence initial={false}>
              {openBranch.performance && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  exit={{ opacity: 0, height: 0 }}
                  transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
                  className="overflow-hidden"
                >
                  {renderLeaves(PERF_LEAVES, 'perf')}
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {/* Scalability Branch */}
          <div>
            <button
              type="button"
              onClick={() =>
                setOpenBranch((prev) => ({ ...prev, scalability: !prev.scalability }))
              }
              aria-expanded={openBranch.scalability}
              className={`w-full rounded-2xl border px-5 py-4 flex items-center justify-between gap-3 text-left transition-all cursor-pointer ${
                openBranch.scalability
                  ? 'border-sky-400/50 bg-sky-500/[0.09]'
                  : 'border-sky-500/25 bg-[#121722] hover:border-sky-400/45'
              }`}
            >
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-sky-400/30 bg-sky-500/15 text-sky-400">
                  <Maximize2 className="h-4 w-4" />
                </div>
                <div>
                  <div className="text-sm font-semibold text-zinc-100">Scalability (S-Score)</div>
                  <div className="font-mono text-[11px] text-zinc-400">3 components</div>
                </div>
              </div>

              <div className="flex items-center gap-3">
                <span className="font-mono text-xl font-bold text-sky-400">20%</span>
                <ChevronDown
                  className={`h-4 w-4 text-sky-400 transition-transform duration-200 ${
                    openBranch.scalability ? 'rotate-180' : ''
                  }`}
                />
              </div>
            </button>

            <AnimatePresence initial={false}>
              {openBranch.scalability && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  exit={{ opacity: 0, height: 0 }}
                  transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
                  className="overflow-hidden"
                >
                  {renderLeaves(SCALE_LEAVES, 'scale')}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      </div>
    </section>
  );
};
