'use client';

// The Usage page's headline numbers: turns, input and output tokens, and the
// provided models' estimated cost where the deployment has any, each with its
// change from the window before and the window it is from. The relay records
// cost by whole UTC day, so the cost's change is from as many whole UTC days
// before its own.

import type {
  AdminUsageAggregate,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { formatUsd } from '@/lib/money';

import { number } from '../shared';
import {
  cachedShare,
  changeReading,
  dayRange,
  metricDisplay,
  metricValue,
  previousDaysName,
  previousLabel,
  type ChangeReading,
  type UsageMetric,
} from './dashboard';

export const HEADLINE: { metric: UsageMetric; label: string; hint: string }[] = [
  { metric: 'turns', label: 'Turns', hint: 'Turns created in this window, from every session.' },
  {
    metric: 'tokens_in',
    label: 'Input tokens',
    hint: 'Input tokens these turns’ agents reported, cache reads included.',
  },
  {
    metric: 'tokens_out',
    label: 'Output tokens',
    hint: 'Output tokens these turns’ agents reported, reasoning included.',
  },
];

/** What the provided models' cost counts, said on its headline and its column. */
export function costHint(cost: AdminUsageProvidedCost): string {
  const estimated = cost.estimated_requests;
  const days = dayRange(cost.first_day, cost.last_day);
  const requests = `${number(estimated)} request${estimated === 1 ? ' was' : 's were'}`;
  return [
    'Provided models only: their requests at the prices their provider lists, as the model relay recorded them.',
    `The relay records cost by whole UTC day, so this covers ${days}, which can start before the window and end after it.`,
    'An estimate, not a bill. Owners’ own connections are billed by their providers and are not included.',
    ...(estimated > 0
      ? [`${requests} recorded by estimate: the provider’s answer named no usage.`]
      : []),
  ].join(' ');
}

/**
 * Whether the headline shows a cost: only where the relay recorded
 * provided-model requests, on its days or the days it is compared with.
 */
export function showsCost(cost: AdminUsageProvidedCost | null): cost is AdminUsageProvidedCost {
  return cost !== null && (cost.requests > 0 || cost.previous.requests > 0);
}

export function Headline({
  summary,
  previous,
  cost,
  filters,
}: {
  summary: AdminUsageAggregate;
  previous: AdminUsageAggregate | null;
  cost: AdminUsageProvidedCost | null;
  filters: AdminUsageFilters;
}) {
  const earlier = previousLabel(filters);
  return (
    <dl className="mt-8 grid grid-cols-2 gap-x-8 gap-y-6 sm:grid-cols-3 lg:grid-cols-5">
      {HEADLINE.map(({ metric, label, hint }) => {
        const shown = metricDisplay(summary, metric);
        const cached = metric === 'tokens_in' ? cachedShare(summary) : null;
        return (
          <Tile
            key={metric}
            label={label}
            hint={hint}
            display={shown.display}
            exact={shown.exact}
            change={
              previous
                ? changeReading(metricValue(summary, metric), metricValue(previous, metric))
                : null
            }
            before={previous ? metricDisplay(previous, metric).display : null}
            earlier={earlier}
            notes={cached === null ? [] : [`${Math.round(cached * 100)}% cached`]}
          />
        );
      })}
      {showsCost(cost) && (
        <Tile
          label="Estimated cost"
          hint={costHint(cost)}
          display={formatUsd(cost.cost_microusd)}
          exact={formatUsd(cost.cost_microusd, { precise: true })}
          change={changeReading(cost.cost_microusd, cost.previous.cost_microusd, formatUsd)}
          before={formatUsd(cost.previous.cost_microusd)}
          earlier={previousDaysName(cost.previous)}
          days={dayRange(cost.previous.first_day, cost.previous.last_day)}
          notes={['provided models', 'whole UTC days']}
        />
      )}
    </dl>
  );
}

/**
 * One headline number, its change from the window before with that window
 * named, and notes beside the change.
 */
function Tile({
  label,
  hint,
  display,
  exact,
  change,
  before,
  earlier,
  days,
  notes,
}: {
  label: string;
  hint: string;
  display: string;
  exact: string | null;
  change: ChangeReading | null;
  before: string | null;
  /** The window the change is from, as the tile names it: `previous 7 days`. */
  earlier: string;
  /** Its days, where its name leaves them out: in the tooltip, and to a screen reader. */
  days?: string;
  notes: string[];
}) {
  const relative = change?.absolute && change.relative ? ` (${change.relative})` : '';
  const named = days ? `${earlier}, ${days}` : earlier;
  return (
    <div className="min-w-0">
      <dt className="text-xs text-gray-500 dark:text-gray-400" title={hint}>
        {label}
      </dt>
      <dd
        className="mt-1 truncate text-2xl font-semibold tabular-nums tracking-tight text-gray-900 dark:text-gray-50"
        title={exact !== null && exact !== display ? exact : undefined}
      >
        {display}
      </dd>
      {/* A note goes under the change where the two do not fit on one line. */}
      <dd className="mt-0.5 flex min-h-4 flex-wrap gap-x-2 text-xs leading-4 tabular-nums text-gray-500 dark:text-gray-400">
        {change && before !== null && (
          <span title={`${capitalize(named)}: ${before}${relative}`}>
            {change.text}
            {/* The window the change is from, so that +315% says what it compares. */}
            <span>
              {change.absolute ? ' in the ' : ' from the '}
              <span className="whitespace-nowrap">{earlier}</span>
              {days && <span className="sr-only">, {days}</span>}
            </span>
          </span>
        )}
        {notes.map((note) => (
          <span key={note} className="whitespace-nowrap">
            {note}
          </span>
        ))}
      </dd>
    </div>
  );
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
