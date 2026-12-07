import { DonutCard } from './DonutCard';
import { CATEGORIES, type OutcomeCounts } from './outcomes';

const pct = (n: number, total: number) => (total ? Math.round((n / total) * 100) : 0);

interface StatsDonutProps {
  stats: OutcomeCounts | null | undefined;
  title?: string;
  subtitle?: string;
  /** Narrow column (admin overview): tighter spacing, legend always below the ring.
      Otherwise the legend moves beside the ring when the card is wide enough. */
  compact?: boolean;
}

/** Search outcome split as a donut (total inside) with the legend centred below it. */
export function StatsDonut({ stats, title = 'Search outcomes', subtitle, compact = false }: StatsDonutProps) {
  const loading = !stats;
  const rows = CATEGORIES.map(c => ({ ...c, count: Number(stats?.[c.key]) || 0 })).filter(
    c => !c.optional || c.count > 0,
  );
  const total = rows.reduce((sum, r) => sum + r.count, 0);
  const completed = Number(stats?.completed) || 0;

  const summary = total
    ? `${total} searches: ${rows.map(r => `${r.count} ${r.label.toLowerCase()}`).join(', ')}.`
    : 'No searches yet.';
  const defaultSubtitle = loading
    ? 'Loading…'
    : total
      ? `${completed} of ${total} searches completed (${pct(completed, total)}%)`
      : 'Results appear here after your first search.';

  return (
    <DonutCard
      title={title}
      subtitle={subtitle ?? defaultSubtitle}
      rows={rows}
      unit={['search', 'searches']}
      summary={summary}
      compact={compact}
    />
  );
}
