import React, { useMemo, useState } from 'react';
import {
  Monitor,
  Globe,
  Server,
  Database,
  Activity,
  ArrowRight,
  Network,
  LayoutGrid,
  X
} from 'lucide-react';

interface GraphNode {
  id: string;
  label: string;
}

interface GraphEdge {
  source: string;
  target: string;
}

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

type CategoryKey = 'ui' | 'gateway' | 'business' | 'infra' | 'observability';

interface CategoryMeta {
  key: CategoryKey;
  title: string;
  subtitle: string;
  Icon: React.FC<{ className?: string }>;
  accentClass: string;
}

const CATEGORIES: CategoryMeta[] = [
  {
    key: 'ui',
    title: 'User Interface',
    subtitle: 'Web & client apps',
    Icon: Monitor,
    accentClass: 'text-blue-400',
  },
  {
    key: 'gateway',
    title: 'API Gateway',
    subtitle: 'Edge routing & entrypoints',
    Icon: Globe,
    accentClass: 'text-purple-400',
  },
  {
    key: 'business',
    title: 'Business Services',
    subtitle: 'Core domain microservices',
    Icon: Server,
    accentClass: 'text-emerald-400',
  },
  {
    key: 'infra',
    title: 'Shared Infrastructure',
    subtitle: 'Config, registry & data stores',
    Icon: Database,
    accentClass: 'text-amber-400',
  },
  {
    key: 'observability',
    title: 'Observability',
    subtitle: 'Tracing, metrics & monitoring',
    Icon: Activity,
    accentClass: 'text-cyan-400',
  },
];

function classifyServiceCategory(name: string): CategoryKey {
  const s = name.toLowerCase();
  if (/(^|[-_])(ui|frontend|web|admin-server|client)([-_]|$)/.test(s)) return 'ui';
  if (/(^|[-_])(gateway|api-gateway|edge|proxy|ingress|nginx|traefik)([-_]|$)/.test(s)) return 'gateway';
  if (/(otel|collector|zipkin|jaeger|prometheus|grafana|loki|tempo|tracing|metrics|monitor|telemetry)/.test(s)) {
    return 'observability';
  }
  if (/(config|discovery|eureka|consul|vault|registry|db|postgres|mysql|mongo|redis|kafka|rabbit|mq|broker|cache)/.test(s)) {
    return 'infra';
  }
  return 'business';
}

const riskDotClass = (callers: number) =>
  callers > 1 ? 'bg-rose-500' : callers === 1 ? 'bg-purple-500' : 'bg-emerald-500';

const riskBorderClass = (callers: number, isSelected: boolean) => {
  if (isSelected) return 'border-text-primary ring-1 ring-text-primary/40 bg-surface-secondary';
  if (callers > 1) return 'border-rose-500/40 hover:border-rose-400/70 bg-surface';
  if (callers === 1) return 'border-purple-500/40 hover:border-purple-400/70 bg-surface';
  return 'border-emerald-500/35 hover:border-emerald-400/70 bg-surface';
};

const riskHexColor = (consumers: number) =>
  consumers > 1 ? '#f43f5e' : consumers === 1 ? '#a855f7' : '#10b981';

export const ServiceDependencyGraph: React.FC<Props> = ({ nodes, edges }) => {
  const [selected, setSelected] = useState<string | null>(null);
  const [showFullGraph, setShowFullGraph] = useState(false);

  const {
    incoming,
    outgoing,
    directCallers,
    directDeps,
    affectedCount,
    groupedNodes,
    fullGraphLayout,
  } = useMemo(() => {
    const ids = nodes.map((n) => n.id);
    const inc: Record<string, number> = {};
    const out: Record<string, number> = {};
    const callersMap: Record<string, string[]> = {};
    const depsMap: Record<string, string[]> = {};

    ids.forEach((id) => {
      inc[id] = 0;
      out[id] = 0;
      callersMap[id] = [];
      depsMap[id] = [];
    });

    edges.forEach((e) => {
      if (e.target in inc) inc[e.target]++;
      if (e.source in out) out[e.source]++;
      if (e.target in callersMap && !callersMap[e.target].includes(e.source)) {
        callersMap[e.target].push(e.source);
      }
      if (e.source in depsMap && !depsMap[e.source].includes(e.target)) {
        depsMap[e.source].push(e.target);
      }
    });

    Object.values(callersMap).forEach((arr) => arr.sort());
    Object.values(depsMap).forEach((arr) => arr.sort());

    // Transitive callers (affected services if `selected` changes) via cycle-safe BFS
    let affected = 0;
    if (selected && selected in callersMap) {
      const visited = new Set<string>([selected]);
      const queue = [...callersMap[selected]];
      queue.forEach((c) => visited.add(c));
      while (queue.length > 0) {
        const cur = queue.shift()!;
        affected++;
        for (const upstream of callersMap[cur] || []) {
          if (!visited.has(upstream)) {
            visited.add(upstream);
            queue.push(upstream);
          }
        }
      }
    }

    const byCat: Record<CategoryKey, GraphNode[]> = {
      ui: [],
      gateway: [],
      business: [],
      infra: [],
      observability: [],
    };
    [...nodes]
      .sort((a, b) => a.label.localeCompare(b.label))
      .forEach((n) => {
        byCat[classifyServiceCategory(n.id)].push(n);
      });

    // Optional full SVG graph layout (only computed when needed)
    const layer0 = ids.filter((id) => inc[id] === 0).sort();
    const layer1 = ids.filter((id) => inc[id] === 1).sort((a, b) => inc[b] - inc[a]);
    const layer2 = ids.filter((id) => inc[id] >= 2).sort((a, b) => inc[b] - inc[a]);
    const grouped = [layer0, layer1, layer2].filter((l) => l.length > 0);
    const rows: string[][] = [];
    grouped.forEach((group) => {
      for (let i = 0; i < group.length; i += 3) rows.push(group.slice(i, i + 3));
    });
    const bw = 114;
    const bh = 38;
    const gapX = 16;
    const gapY = 42;
    const padX = 18;
    const padY = 18;
    const maxCols = Math.max(1, ...rows.map((r) => r.length));
    const w = Math.max(360, padX * 2 + maxCols * bw + (maxCols - 1) * gapX);
    const h = Math.max(180, padY * 2 + rows.length * bh + Math.max(0, rows.length - 1) * gapY);
    const pos: Record<string, { x: number; y: number }> = {};
    rows.forEach((row, rIdx) => {
      const rowWidth = row.length * bw + (row.length - 1) * gapX;
      const startX = (w - rowWidth) / 2;
      const y = padY + rIdx * (bh + gapY);
      row.forEach((id, cIdx) => {
        pos[id] = { x: startX + cIdx * (bw + gapX), y };
      });
    });

    return {
      incoming: inc,
      outgoing: out,
      directCallers: selected ? callersMap[selected] || [] : [],
      directDeps: selected ? depsMap[selected] || [] : [],
      affectedCount: affected,
      groupedNodes: byCat,
      fullGraphLayout: { rows, pos, width: w, height: h, boxW: bw, boxH: bh },
    };
  }, [nodes, edges, selected]);

  if (nodes.length === 0) return null;

  const isRelatedEdge = (e: GraphEdge) =>
    selected === null || e.source === selected || e.target === selected;

  const isRelatedNode = (id: string) =>
    selected === null ||
    id === selected ||
    edges.some((e) => (e.source === selected && e.target === id) || (e.target === selected && e.source === id));

  const edgePath = (srcId: string, tgtId: string) => {
    const { pos, boxW, boxH } = fullGraphLayout;
    const a = pos[srcId];
    const b = pos[tgtId];
    if (!a || !b) return '';
    const sx = a.x + boxW / 2;
    const sy = a.y + boxH;
    const ex = b.x + boxW / 2;
    const ey = b.y;
    if (a.y >= b.y) {
      const syAlt = a.y + boxH / 2;
      const eyAlt = b.y + boxH / 2;
      const dir = a.x < b.x ? 1 : -1;
      const startX = a.x + (dir > 0 ? boxW : 0);
      const endX = b.x + (dir > 0 ? 0 : boxW);
      const midX = (startX + endX) / 2;
      return `M ${startX} ${syAlt} Q ${midX} ${Math.min(syAlt, eyAlt) - 22} ${endX} ${eyAlt}`;
    }
    const midY = (sy + ey) / 2;
    return `M ${sx} ${sy} C ${sx} ${midY}, ${ex} ${midY}, ${ex} ${ey}`;
  };

  return (
    <div className="w-full space-y-6">
      {/* Header & View Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-text-secondary">
          <span className="font-semibold text-text-primary">{nodes.length} services</span> •{' '}
          <span>{edges.length} recorded links</span>
          <span className="text-text-muted ml-2 hidden sm:inline">
            (Click any service to inspect its direct callers and dependencies)
          </span>
        </div>
        <div className="flex items-center gap-2">
          {selected && (
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="px-3 py-1.5 rounded-lg text-xs font-mono bg-surface-secondary border border-border text-text-secondary hover:text-text-primary"
            >
              Clear Focus
            </button>
          )}
          <button
            type="button"
            onClick={() => setShowFullGraph((v) => !v)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-surface-secondary border border-border text-text-primary hover:border-purple-500/40 transition-colors"
          >
            {showFullGraph ? <LayoutGrid className="w-4 h-4 text-purple-400" /> : <Network className="w-4 h-4 text-purple-400" />}
            {showFullGraph ? 'Clean Architecture View' : 'View Full Dependency Graph'}
          </button>
        </div>
      </div>

      {/* Selected Service Focused Relationship Panel */}
      {selected && (
        <div className="rounded-xl bg-surface border border-purple-500/40 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-2.5">
            <div className="flex items-center gap-2">
              <span className={`w-2.5 h-2.5 rounded-full ${riskDotClass(incoming[selected] ?? 0)}`} />
              <span className="font-mono font-bold text-sm text-text-primary">{selected}</span>
              <span className="text-[11px] font-mono text-text-muted">
                ({incoming[selected] ?? 0} callers • {outgoing[selected] ?? 0} dependencies • {affectedCount} affected upstream)
              </span>
            </div>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="p-1 rounded text-text-muted hover:text-text-primary"
              aria-label="Close service details"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Mini Directional Flow Diagram */}
          <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] gap-3 items-center">
            <div className="p-3 rounded-lg bg-background/60 border border-border/60 space-y-1.5">
              <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted">
                Direct Callers ({directCallers.length})
              </div>
              {directCallers.length === 0 ? (
                <div className="text-xs text-text-muted">No recorded callers</div>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {directCallers.map((caller) => (
                    <button
                      key={caller}
                      type="button"
                      onClick={() => setSelected(caller)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded bg-surface-secondary border border-border text-[11px] font-mono text-text-primary hover:border-purple-400"
                    >
                      <span>{caller}</span>
                      <ArrowRight className="w-3 h-3 text-purple-400" />
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex justify-center">
              <div className="px-3 py-2 rounded-lg bg-purple-500/15 border border-purple-500/40 font-mono text-xs font-bold text-text-primary text-center">
                {selected}
              </div>
            </div>

            <div className="p-3 rounded-lg bg-background/60 border border-border/60 space-y-1.5">
              <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted">
                Direct Dependencies ({directDeps.length})
              </div>
              {directDeps.length === 0 ? (
                <div className="text-xs text-text-muted">No recorded dependencies</div>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {directDeps.map((dep) => (
                    <button
                      key={dep}
                      type="button"
                      onClick={() => setSelected(dep)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded bg-surface-secondary border border-border text-[11px] font-mono text-text-primary hover:border-purple-400"
                    >
                      <ArrowRight className="w-3 h-3 text-emerald-400" />
                      <span>{dep}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Default View: Clean Vector Architecture Grid OR Full SVG Graph */}
      {!showFullGraph ? (
        <div className="space-y-6">
          {CATEGORIES.filter((cat) => groupedNodes[cat.key].length > 0).map((cat) => {
            const Icon = cat.Icon;
            const items = groupedNodes[cat.key];
            return (
              <div key={cat.key} className="space-y-3">
                <div className="flex items-center gap-2.5 text-sm">
                  <Icon className={`w-4 h-4 ${cat.accentClass}`} />
                  <span className="font-semibold text-text-primary">{cat.title}</span>
                  <span className="text-xs text-text-muted">— {cat.subtitle}</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                  {items.map((n) => {
                    const callers = incoming[n.id] ?? 0;
                    const deps = outgoing[n.id] ?? 0;
                    const isSelected = selected === n.id;
                    const isDirectNeighbor =
                      selected !== null && (directCallers.includes(n.id) || directDeps.includes(n.id));
                    const dimmed = selected !== null && !isSelected && !isDirectNeighbor;

                    return (
                      <button
                        key={n.id}
                        type="button"
                        onClick={() => setSelected((prev) => (prev === n.id ? null : n.id))}
                        className={`text-left p-4 rounded-xl border transition-all flex items-center gap-3.5 ${riskBorderClass(
                          callers,
                          isSelected
                        )} ${dimmed ? 'opacity-40' : 'opacity-100'}`}
                      >
                        <div className="w-10 h-10 rounded-lg bg-surface-secondary border border-border/60 flex items-center justify-center shrink-0">
                          <Icon className={`w-5 h-5 ${cat.accentClass}`} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className={`w-2 h-2 rounded-full shrink-0 ${riskDotClass(callers)}`} />
                            <span className="font-mono text-sm font-semibold text-text-primary truncate">
                              {n.label}
                            </span>
                          </div>
                          <div className="text-xs font-mono text-text-muted mt-1">
                            {callers} {callers === 1 ? 'caller' : 'callers'} • {deps} {deps === 1 ? 'dep' : 'deps'}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-xl bg-background/80 border border-border/50 overflow-x-auto p-4 min-h-[420px]">
          <svg viewBox={`0 0 ${fullGraphLayout.width} ${fullGraphLayout.height}`} className="w-full h-auto min-h-[380px] select-none min-w-[480px]">
            <defs>
              <marker id="arrowActive" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#a855f7" />
              </marker>
              <marker id="arrowSoft" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#52525b" />
              </marker>
            </defs>
            {edges.map((e, i) => {
              const active = isRelatedEdge(e);
              const highlighted = selected !== null && active;
              return (
                <path
                  key={`${e.source}-${e.target}-${i}`}
                  d={edgePath(e.source, e.target)}
                  fill="none"
                  stroke={highlighted ? '#a855f7' : '#52525b'}
                  strokeWidth={highlighted ? 2 : 1.1}
                  strokeDasharray={highlighted ? '5 3' : undefined}
                  markerEnd={highlighted ? 'url(#arrowActive)' : 'url(#arrowSoft)'}
                  opacity={selected === null ? 0.32 : highlighted ? 0.95 : 0.08}
                />
              );
            })}
            {nodes.map((n) => {
              const p = fullGraphLayout.pos[n.id];
              if (!p) return null;
              const callers = incoming[n.id] ?? 0;
              const deps = outgoing[n.id] ?? 0;
              const color = riskHexColor(callers);
              const active = isRelatedNode(n.id);
              const shortName = n.label.length > 16 ? `${n.label.slice(0, 14)}..` : n.label;
              return (
                <g
                  key={n.id}
                  transform={`translate(${p.x}, ${p.y})`}
                  onClick={() => setSelected((prev) => (prev === n.id ? null : n.id))}
                  style={{ cursor: 'pointer', opacity: active ? 1 : 0.25 }}
                >
                  <rect
                    width={fullGraphLayout.boxW}
                    height={fullGraphLayout.boxH}
                    rx={8}
                    fill="#10141A"
                    stroke={selected === n.id ? '#F1F5F9' : color}
                    strokeWidth={selected === n.id ? 2 : 1.4}
                  />
                  <circle cx={12} cy={fullGraphLayout.boxH / 2} r={3.5} fill={color} />
                  <text x={21} y={16} fontSize="10" fontWeight="600" fill="#F1F5F9" fontFamily="ui-monospace, monospace">
                    {shortName}
                  </text>
                  <text x={21} y={29} fontSize="8.5" fill="#8B95A3" fontFamily="ui-monospace, monospace">
                    {callers} {callers === 1 ? 'caller' : 'callers'} • {deps} deps
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      )}

      {/* Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/50 text-[10px] text-text-muted font-mono">
        <div className="flex flex-wrap items-center gap-4">
          <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-emerald-500" /> 0 callers (leaf)</span>
          <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-purple-500" /> 1 caller</span>
          <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-rose-500" /> 2+ callers (shared provider)</span>
        </div>
        <span>Grouping is visual only; links reflect recorded registry edges.</span>
      </div>
    </div>
  );
};
