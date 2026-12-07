import type { ReactNode } from 'react';
import { startOffsets } from '@/lib/math';

/** Small visuals for the admin overview. Every visual has a text equivalent. */

export interface Part {
  key: string;
  label: string;
  value: number;
  color?: string | null;
  track?: boolean;
  note?: string;
}

/* Thin ring near the edge of the 64-unit box, leaving a wide hole for text. */
const RING_R = 29;
const RING_C = 2 * Math.PI * RING_R;

/** Small ring: parts of one whole. A part with track: true is the unfilled track. */
export function MiniDonut({ parts, label }: { parts: Part[]; label: string }) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  const filled = parts.filter(p => p.value > 0 && !p.track);
  const gap = filled.length > 1 || parts.some(p => p.track && p.value > 0) ? 2.5 : 0;
  const lengths = parts.map(p => (total ? (p.value / total) * RING_C : 0));
  const offsets = startOffsets(lengths);
  return (
    <svg
      className="ov-ring"
      viewBox="0 0 64 64"
      role="img"
      aria-label={`${label}: ${parts.map(p => `${p.value} ${p.label.toLowerCase()}`).join(', ')}`}
    >
      <circle cx="32" cy="32" r={RING_R} className="ov-ring-track" />
      <g transform="rotate(-90 32 32)">
        {total > 0 &&
          parts.map((p, i) => {
            const len = lengths[i] ?? 0;
            const start = offsets[i] ?? 0;
            if (p.track || !p.value) return null;
            return (
              <circle
                key={p.key}
                cx="32"
                cy="32"
                r={RING_R}
                stroke={p.color ?? undefined}
                strokeDasharray={`${Math.max(len - gap, 0.001)} ${RING_C}`}
                strokeDashoffset={-start}
              >
                <title>{`${p.label}: ${p.value}`}</title>
              </circle>
            );
          })}
      </g>
    </svg>
  );
}

export function DetailList({ rows }: { rows: Part[] }) {
  return (
    <ul className="ov-details">
      {rows.map(r => (
        <li key={r.key} className={r.value ? '' : 'is-empty'}>
          {r.color ? (
            <span className="activity-swatch" style={{ background: r.color }} />
          ) : (
            <span className={r.track ? 'activity-swatch is-blank' : ''} />
          )}
          <span>{r.label}</span>
          <b>{r.value.toLocaleString()}</b>
          {r.note && <small>{r.note}</small>}
        </li>
      ))}
    </ul>
  );
}

export interface BarItem {
  key: string | number;
  label: string;
  sub?: string;
  value: number;
  lead?: ReactNode;
}

export function BarList({
  items,
  color = 'var(--viz-series)',
  unit,
  emptyText,
}: {
  items: BarItem[];
  color?: string;
  unit: string;
  emptyText?: string;
}) {
  if (!items.length) return <div className="table-empty">{emptyText}</div>;
  const max = Math.max(...items.map(i => i.value));
  return (
    <ol className="ov-bars">
      {items.map(item => (
        <li key={item.key}>
          <span className="ov-bars-name">
            {item.lead}
            <span className="ov-list-text">
              <strong>{item.label}</strong>
              {item.sub && <small>{item.sub}</small>}
            </span>
          </span>
          <span className="ov-bars-track" aria-hidden="true">
            <span style={{ width: `${(item.value / max) * 100}%`, background: color }} />
          </span>
          <span className="ov-bars-value">
            {item.value.toLocaleString()}
            <span className="sr-only"> {unit}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}
