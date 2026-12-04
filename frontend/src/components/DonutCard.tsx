import { useId, useState, type ReactNode } from 'react';
import { startOffsets } from '@/lib/math';
import '@/styles/stats-donut.css';

/* Ring geometry in a 140-unit box: thin and near the edge, leaving a wide hole
   for the total inside it. */
const R = 62;
const STROKE = 9.4; // about 11.5 px at the 170 px ring size
const C = 2 * Math.PI * R;
const GAP = 2.5;
const pct = (n: number, total: number) => (total ? Math.round((n / total) * 100) : 0);

export interface DonutRow {
  key: string;
  label: string;
  color: string;
  count: number;
}

interface DonutCardProps {
  title: string;
  subtitle: string;
  /** Fixed order: colour follows the row, never its rank. Rows with 0 stay in the legend. */
  rows: ReadonlyArray<DonutRow>;
  /** Caption under the total: [singular, plural]. */
  unit: readonly [string, string];
  /** Screen-reader summary of the ring. */
  summary: string;
  /** Display format for the total and the legend counts. */
  format?: (n: number) => string;
  /** Narrow column (admin overview): tighter spacing, legend always below the ring.
      Otherwise the legend moves beside the ring when the card is wide enough. */
  compact?: boolean;
  /** Shown at the right of the title, e.g. an info button. */
  action?: ReactNode;
}

/** A split as a donut (total inside) with the legend centred below it. Hovering a segment or legend row shows its share. */
export function DonutCard({
  title,
  subtitle,
  rows,
  unit,
  summary,
  format = n => n.toLocaleString(),
  compact = false,
  action,
}: DonutCardProps) {
  const [active, setActive] = useState<string | null>(null);
  const titleId = useId();
  const total = rows.reduce((sum, r) => sum + r.count, 0);
  const visible = rows.filter(r => r.count > 0);
  const focus = rows.find(r => r.key === active && r.count > 0);

  const lengths = visible.map(row => (row.count / total) * C);
  const offsets = startOffsets(lengths);
  const segments = visible.map((row, i) => {
    const len = lengths[i] ?? 0;
    const gap = visible.length > 1 ? Math.min(GAP, len / 2) : 0;
    return { ...row, dash: Math.max(len - gap, 0.001), offset: offsets[i] ?? 0 };
  });

  return (
    <section className={`donut-card${compact ? ' is-compact' : ''}`} aria-labelledby={titleId}>
      <div className={`donut-head${action ? ' has-action' : ''}`}>
        <div>
          <h2 id={titleId}>{title}</h2>
          <p>{subtitle}</p>
        </div>
        {action}
      </div>
      <div className="donut-body">
        <div className="donut-chart">
          <svg viewBox="0 0 140 140" role="img" aria-label={summary}>
            <circle className="donut-track" cx="70" cy="70" r={R} strokeWidth={STROKE} />
            <g transform="rotate(-90 70 70)">
              {segments.map(s => (
                <circle
                  key={s.key}
                  className={`donut-seg ${focus && focus.key !== s.key ? 'is-dim' : ''}`}
                  cx="70"
                  cy="70"
                  r={R}
                  stroke={s.color}
                  strokeWidth={STROKE}
                  strokeDasharray={`${s.dash} ${C}`}
                  strokeDashoffset={-s.offset}
                  onPointerEnter={() => setActive(s.key)}
                  onPointerLeave={() => setActive(null)}
                />
              ))}
            </g>
          </svg>
          <div className="donut-center">
            <div className="donut-total" aria-hidden="true">
              <strong>{format(focus ? focus.count : total)}</strong>
              <span>
                {focus ? `${focus.label} · ${pct(focus.count, total)}%` : total === 1 ? unit[0] : unit[1]}
              </span>
            </div>
          </div>
        </div>
        <ul className="donut-legend">
          {rows.map(row => (
            <li
              key={row.key}
              className={`${focus && focus.key !== row.key ? 'is-dim' : ''} ${row.count === 0 ? 'is-empty' : ''}`}
              // Focusable legend rows highlight their segment for keyboard users too.
              // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
              tabIndex={row.count ? 0 : undefined}
              onPointerEnter={() => setActive(row.key)}
              onPointerLeave={() => setActive(null)}
              onFocus={() => setActive(row.key)}
              onBlur={() => setActive(null)}
            >
              <span className="donut-swatch" style={{ background: row.color }} />
              <span className="donut-label">{row.label}</span>
              <span className="donut-count">{format(row.count)}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
