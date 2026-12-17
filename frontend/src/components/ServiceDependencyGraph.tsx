import React, { useMemo, useState } from 'react';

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

const riskColor = (consumers: number) =>
  consumers > 1 ? '#f43f5e' : consumers === 1 ? '#a855f7' : '#10b981';

/**
 * Simple, clutter-free layered dependency diagram.
 * Top row: edge/consumer services (0 callers).
 * Bottom rows: shared providers sorted by caller count.
 * Hover or click any service to highlight only its direct links.
 */
export const ServiceDependencyGraph: React.FC<Props> = ({ nodes, edges }) => {
  const [selected, setSelected] = useState<string | null>(null);

  const { layers, incoming, outgoing, pos, width, height, boxW, boxH } = useMemo(() => {
    const ids = nodes.map(n => n.id);
    const inc: Record<string, number> = {};
    const out: Record<string, number> = {};
    ids.forEach(id => {
      inc[id] = 0;
      out[id] = 0;
    });
    edges.forEach(e => {
      if (e.target in inc) inc[e.target]++;
      if (e.source in out) out[e.source]++;
    });

    // Group into clean layers:
    // Layer 0: Leaf callers (0 incoming callers)
    // Layer 1: Mid-tier services (1 incoming caller)
    // Layer 2: Core shared providers (2+ incoming callers)
    const layer0 = ids.filter(id => inc[id] === 0).sort();
    const layer1 = ids.filter(id => inc[id] === 1).sort((a, b) => inc[b] - inc[a]);
    const layer2 = ids.filter(id => inc[id] >= 2).sort((a, b) => inc[b] - inc[a]);

    const grouped = [layer0, layer1, layer2].filter(l => l.length > 0);
    // Split any wide row (> 3 items) into chunks of 3 so cards never crowd
    const rows: string[][] = [];
    grouped.forEach(group => {
      for (let i = 0; i < group.length; i += 3) {
        rows.push(group.slice(i, i + 3));
      }
    });

    const bw = 114;
    const bh = 38;
    const gapX = 16;
    const gapY = 42;
    const padX = 18;
    const padY = 18;

    const maxCols = Math.max(1, ...rows.map(r => r.length));
    const w = Math.max(360, padX * 2 + maxCols * bw + (maxCols - 1) * gapX);
    const h = Math.max(180, padY * 2 + rows.length * bh + Math.max(0, rows.length - 1) * gapY);

    const positions: Record<string, { x: number; y: number }> = {};
    rows.forEach((row, rIdx) => {
      const rowWidth = row.length * bw + (row.length - 1) * gapX;
      const startX = (w - rowWidth) / 2;
      const y = padY + rIdx * (bh + gapY);
      row.forEach((id, cIdx) => {
        positions[id] = { x: startX + cIdx * (bw + gapX), y };
      });
    });

    return {
      layers: rows,
      incoming: inc,
      outgoing: out,
      pos: positions,
      width: w,
      height: h,
      boxW: bw,
      boxH: bh,
    };
  }, [nodes, edges]);

  const isRelatedEdge = (e: GraphEdge) =>
    selected === null || e.source === selected || e.target === selected;

  const isRelatedNode = (id: string) =>
    selected === null ||
    id === selected ||
    edges.some(e => (e.source === selected && e.target === id) || (e.target === selected && e.source === id));

  const edgePath = (srcId: string, tgtId: string) => {
    const a = pos[srcId];
    const b = pos[tgtId];
    if (!a || !b) return '';
    const sx = a.x + boxW / 2;
    const sy = a.y + boxH;
    const ex = b.x + boxW / 2;
    const ey = b.y;

    // Same row or upward edge: curve cleanly from side/top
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

  if (layers.length === 0) return null;

  return (
    <div className="relative rounded-lg bg-background/60 border border-border/50 overflow-hidden">
      <div className="px-3 pt-2.5 flex items-center justify-between text-[10px] font-mono text-text-muted">
        <span>{selected ? `Focused: ${selected}` : 'Hover or click a service to trace links'}</span>
        {selected && (
          <button
            onClick={() => setSelected(null)}
            className="text-purple-400 hover:underline"
          >
            Reset
          </button>
        )}
      </div>

      <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-auto select-none">
        <defs>
          <marker id="arrowActive" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#a855f7" />
          </marker>
          <marker id="arrowSoft" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#52525b" />
          </marker>
        </defs>

        {/* Edges */}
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
              style={{ transition: 'opacity 0.2s, stroke 0.2s' }}
            />
          );
        })}

        {/* Service Cards */}
        {nodes.map(n => {
          const p = pos[n.id];
          if (!p) return null;
          const callers = incoming[n.id] ?? 0;
          const deps = outgoing[n.id] ?? 0;
          const color = riskColor(callers);
          const active = isRelatedNode(n.id);
          const shortName = n.label.length > 16 ? `${n.label.slice(0, 14)}..` : n.label;

          return (
            <g
              key={n.id}
              transform={`translate(${p.x}, ${p.y})`}
              onMouseEnter={() => setSelected(n.id)}
              onMouseLeave={() => setSelected(null)}
              onClick={() => setSelected(prev => (prev === n.id ? null : n.id))}
              style={{ cursor: 'pointer', opacity: active ? 1 : 0.25, transition: 'opacity 0.2s' }}
            >
              <rect
                width={boxW}
                height={boxH}
                rx={8}
                fill="#111116"
                stroke={selected === n.id ? '#e4e4e7' : color}
                strokeWidth={selected === n.id ? 2 : 1.4}
              />
              <circle cx={12} cy={boxH / 2} r={3.5} fill={color} />
              <text
                x={21}
                y={16}
                fontSize="10"
                fontWeight="600"
                fill="#e4e4e7"
                fontFamily="ui-monospace, monospace"
              >
                {shortName}
              </text>
              <text
                x={21}
                y={29}
                fontSize="8.5"
                fill="#a1a1aa"
                fontFamily="ui-monospace, monospace"
              >
                {callers} {callers === 1 ? 'caller' : 'callers'} • {deps} deps
              </text>
            </g>
          );
        })}
      </svg>

      {/* Legend */}
      <div className="flex items-center justify-center gap-4 pb-2.5 text-[10px] text-text-muted font-mono">
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-500" /> 0 callers</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-purple-500" /> 1 caller</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-rose-500" /> 2+ callers</span>
      </div>
    </div>
  );
};
