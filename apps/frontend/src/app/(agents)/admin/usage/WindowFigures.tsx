'use client';

import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import type {
  AdminUsage,
  AdminUsageAggregate,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';

import { FINE_PRINT } from '../console';
import { number } from '../shared';
import { DailyChart } from './DailyChart';
import { hasNoPrice, notFinal } from './dashboard';
import { costHint, Headline, showsCost } from './Headline';
import { RANKINGS, UNDER_FIGURES } from './places';
import { Ranking, type RankedDimension } from './Ranking';
import { costsByDay, rankedCosts } from './rows';

/** The figures of a window that has turns: in all, day by day, and by user and model. */
export function WindowFigures({
  usage,
  readAt,
  previous,
  filters,
  onNarrow,
}: {
  usage: AdminUsage;
  readAt: number;
  previous: AdminUsage | null;
  filters: AdminUsageFilters;
  onNarrow: (dimension: RankedDimension, key: string) => void;
}) {
  const { summary, provided_cost: cost } = usage;
  const priced = showsCost(cost);
  const ranking = {
    whole: summary,
    filters,
    costHint: priced ? costHint(cost) : '',
    unpriced: Boolean(cost?.unpriced_requests),
    onNarrow,
  };
  return (
    <>
      <Headline
        summary={summary}
        previous={previous?.summary ?? null}
        cost={cost}
        filters={filters}
      />
      <div className={UNDER_FIGURES}>
        <NotFinal summary={summary} />
        <NotInCost cost={cost} />
      </div>
      <DailyChart
        days={usage.days}
        costs={priced ? costsByDay(cost) : null}
        readAt={readAt}
        filters={filters}
      />
      <div className={RANKINGS}>
        <Ranking
          {...ranking}
          title="Users"
          noun="user"
          dimension="user_id"
          breakdown={usage.by_user}
          accounts={usage.accounts}
          costs={priced ? rankedCosts(cost, 'user') : null}
        />
        <Ranking
          {...ranking}
          title="Models"
          noun="model"
          dimension="model"
          breakdown={usage.by_model}
          costs={priced ? rankedCosts(cost, 'model') : null}
        />
      </div>
    </>
  );
}

function NotFinal({ summary }: { summary: AdminUsageAggregate }) {
  const { clauses, detail } = notFinal(summary);
  if (clauses.length === 0) return null;
  return (
    <p className={FINE_PRINT} title={detail.join('\n')}>
      Not final: {clauses.join(' · ')}.
    </p>
  );
}

/** Under the figures and not beside the cost, where one more line would move the chart. */
function NotInCost({ cost }: { cost: AdminUsageProvidedCost | null }) {
  if (!cost?.unpriced_requests || hasNoPrice(cost)) return null;
  const { unpriced_requests: unpriced } = cost;
  return (
    <p className={FINE_PRINT}>
      Not in the cost: {number(unpriced)} request{unpriced === 1 ? '' : 's'} without a price.
    </p>
  );
}

/** In place of the figures of a window without turns. */
export function NoTurns({ onClearFilters }: { onClearFilters?: () => void }) {
  return (
    <EmptyState as="div" className="flex flex-col items-center gap-3 py-10 text-sm">
      {onClearFilters ? (
        <>
          <p role="status">No turns match</p>
          <Button onClick={onClearFilters}>Clear filters</Button>
        </>
      ) : (
        <p>No turns were created in this window.</p>
      )}
    </EmptyState>
  );
}
