import type { AdminOverview } from '@/api/types';
import { DonutCard, type DonutRow } from '@/components/DonutCard';
import { InfoPopover } from '@/components/InfoPopover';
import { formatUsd, plural } from '@/lib/format';

type GeminiCost = AdminOverview['gemini_cost'];

const shortDate = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' });

/** Estimated Gemini spend in the trend window, split into standard, Super mode and wasted (rejected answers). */
export function GeminiCostCard({ cost, days }: { cost: GeminiCost; days: number }) {
  const rows: DonutRow[] = [
    { key: 'standard', label: 'Standard', color: 'var(--viz-cost-standard)', count: cost.standard_usd },
    { key: 'super', label: 'Super mode', color: 'var(--viz-cost-super)', count: cost.super_usd },
    { key: 'wasted', label: 'Wasted', color: 'var(--viz-cost-wasted)', count: cost.wasted_usd },
  ];
  const since = cost.tracked_since ? ` · since ${shortDate(cost.tracked_since)}` : '';
  const subtitle = !cost.requests
    ? `No Gemini requests in the last ${days} days.`
    : cost.avg_per_search_usd != null
      ? `${cost.searches.toLocaleString()} ${plural(cost.searches, 'search', 'searches')} · ${formatUsd(cost.avg_per_search_usd)} each on average${since}`
      : `${cost.requests.toLocaleString()} ${plural(cost.requests, 'request', 'requests')}${since}`;
  const summary = cost.total_usd
    ? `Estimated Gemini cost ${formatUsd(cost.total_usd)}: ${rows.map(r => `${r.label.toLowerCase()} ${formatUsd(r.count)}`).join(', ')}.`
    : 'No Gemini cost.';

  return (
    <DonutCard
      title={`Gemini cost · ${days} days`}
      subtitle={subtitle}
      rows={rows}
      unit={['est. cost', 'est. cost']}
      summary={summary}
      format={formatUsd}
      compact
      action={
        <InfoPopover label="About this cost estimate" title="About this estimate" align="end">
          <p className="mode-info-text">
            On track for about <strong>{formatUsd(cost.month_projected_usd)}</strong> this month (
            {formatUsd(cost.month_to_date_usd)} so far).
          </p>
          {cost.cache_hits > 0 && (
            <p className="mode-info-text">
              Cache saved about <strong>{formatUsd(cost.cache_saved_usd)}</strong> ({cost.cache_hits}{' '}
              {plural(cost.cache_hits, 'search', 'searches')}).
            </p>
          )}
          {cost.unpriced > 0 && (
            <p className="mode-info-text">
              {cost.unpriced} {plural(cost.unpriced, 'request has', 'requests have')} no price set and{' '}
              {plural(cost.unpriced, 'is', 'are')} not counted.
            </p>
          )}
          <p className="mode-info-foot">
            Estimate at paid-tier prices of {shortDate(cost.prices_as_of)}. Your Google Cloud bill is exact.
          </p>
        </InfoPopover>
      }
    />
  );
}
