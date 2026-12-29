'use client';

import type { ReactNode } from 'react';

import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { Outlined } from '@/components/ui/Outlined';
import type {
  AdminUsage,
  AdminUsageAggregate,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';

import { FINE_PRINT } from '../console';
import { number } from '../shared';
import type { ChartMeasure } from './chartDays';
import { DailyChart, type DaysRead } from './DailyChart';
import { hasNoPrice, notFinal } from './dashboard';
import { DaysOutline } from './DaysOutline';
import { costHint, Headline, HeadlineOutline, showsCost } from './Headline';
import { KEPT_IN_SIGHT, RANKINGS, UNDER_FIGURES } from './places';
import { Ranking, RankingOutline, type RankedDimension } from './Ranking';
import { costsByDay, rankedCosts } from './rows';

/** All turns of the window, while the page is held to one user or model and to nothing else. */
export interface Whole {
  /** What the page is held to. */
  dimension: RankedDimension;
  key: string;
  /** Null where it could not be read. */
  usage: AdminUsage | null;
}

const RANKED = {
  user_id: { title: 'Users', noun: 'user', groups: 'by_user' },
  model: { title: 'Models', noun: 'model', groups: 'by_model' },
} as const;

/** The days, with their cost where the relay recorded any. */
const daysRead = (usage: AdminUsage, priced: boolean): DaysRead => ({
  days: usage.days,
  costs: priced && usage.provided_cost ? costsByDay(usage.provided_cost) : null,
});

/** The days of the part. While it is read, no day has one. */
const partRead = (usage: AdminUsage | null): DaysRead =>
  usage ? daysRead(usage, true) : { days: [], costs: null };

/** The figures of a window: in all, day by day, and by user and model. */
export function WindowFigures({
  usage,
  drawn,
  instead,
  readAt,
  previous,
  whole,
  applied,
  measure,
  onMeasure,
  filters,
  onNarrow,
}: {
  /** Null while it is read. */
  usage: AdminUsage | null;
  /** What the days are drawn from: all turns, where they are there, or `usage`. */
  drawn: AdminUsage | null;
  /** Stands there where there are no figures to come. */
  instead: ReactNode;
  readAt: number;
  previous: AdminUsage | null;
  whole: Whole | null;
  /** What the page is held to, each with the button that ends it: there whatever is read. */
  applied: ReactNode;
  measure: ChartMeasure;
  onMeasure: (measure: ChartMeasure) => void;
  filters: AdminUsageFilters;
  onNarrow: (dimension: RankedDimension, key: string | null) => void;
}) {
  return (
    // The page itself keeps a pressed row in place (`useHeldRow`).
    <div className="[overflow-anchor:none]">
      {!instead && (
        <Outlined
          name="admin:usage"
          loading={!usage}
          label="Loading usage…"
          outline={<HeadlineOutline filters={filters} />}
        >
          {usage && (
            <Headline
              summary={usage.summary}
              previous={previous?.summary ?? null}
              cost={usage.provided_cost}
              filters={filters}
            />
          )}
        </Outlined>
      )}
      {(applied || !instead) && (
        <div className={`${UNDER_FIGURES} ${applied ? KEPT_IN_SIGHT : ''}`}>
          {applied}
          {!instead && usage && (
            <>
              <NotFinal summary={usage.summary} />
              <NotInCost cost={usage.provided_cost} />
            </>
          )}
        </div>
      )}
      {instead || (
        <Outlined
          name="admin:usage-days"
          loading={!drawn}
          label="Loading the days…"
          outline={<DaysOutline />}
        >
          {drawn && (
            <>
              <DailyChart
                whole={daysRead(drawn, showsCost(drawn.provided_cost))}
                part={whole?.usage && drawn === whole.usage ? partRead(usage) : null}
                note={
                  whole && !whole.usage
                    ? 'All turns could not be read, so this part is drawn alone.'
                    : undefined
                }
                readAt={readAt}
                measure={measure}
                onMeasure={onMeasure}
                filters={filters}
              />
              <div className={RANKINGS}>
                {(['user_id', 'model'] as const).map((dimension) => (
                  <Rank
                    key={dimension}
                    dimension={dimension}
                    usage={usage}
                    whole={whole}
                    filters={filters}
                    onNarrow={onNarrow}
                  />
                ))}
              </div>
            </>
          )}
        </Outlined>
      )}
    </div>
  );
}

/** The users or the models. The one that the page is held to stays marked among all of them. */
function Rank({
  dimension,
  usage: selected,
  whole,
  filters,
  onNarrow,
}: {
  dimension: RankedDimension;
  usage: AdminUsage | null;
  whole: Whole | null;
  filters: AdminUsageFilters;
  onNarrow: (dimension: RankedDimension, key: string | null) => void;
}) {
  const { groups, ...names } = RANKED[dimension];
  const all = whole?.dimension === dimension ? whole.usage : null;
  // One after the largest is only in the row of the rest, and is then listed by itself.
  const marked = all?.[groups].groups.some(({ key }) => key === whole?.key) ? all : null;
  const usage = marked ?? selected;
  if (!usage)
    return (
      <div aria-hidden>
        <RankingOutline {...names} />
      </div>
    );
  const cost = usage.provided_cost;
  const priced = showsCost(cost);
  return (
    <Ranking
      {...names}
      dimension={dimension}
      breakdown={usage[groups]}
      whole={usage.summary}
      base={marked ? 'all turns' : 'selection'}
      filters={marked ? { ...filters, [dimension]: undefined } : filters}
      chosen={marked && whole ? whole.key : null}
      accounts={dimension === 'user_id' ? usage.accounts : undefined}
      costs={priced ? rankedCosts(cost, names.noun) : null}
      costHint={priced ? costHint(cost) : ''}
      unpriced={Boolean(cost?.unpriced_requests)}
      onNarrow={onNarrow}
    />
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
