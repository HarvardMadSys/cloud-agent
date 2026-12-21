'use client';

// The Usage page's headline numbers: turns, input and output tokens, and the
// provided models' estimated cost where the deployment has any, each with its
// change from the window before.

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
  metricDisplay,
  metricValue,
  previousLabel,
  shortDay,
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
  const days = `${shortDay(cost.first_day)} – ${shortDay(cost.last_day)}`;
  const requests = `${number(estimated)} request${estimated === 1 ? ' was' : 's were'}`;
  return [
    `Provided models only: their requests at the prices their provider lists, as the model relay recorded them on the UTC days ${days}.`,
    'An estimate, not a bill. Owners’ own connections are billed by their providers and are not included.',
    ...(estimated > 0
      ? [`${requests} recorded by estimate: the provider’s answer named no usage.`]
      : []),
  ].join(' ');
}

/** Whether the headline shows a cost: only where the relay recorded provided-model requests. */
export function showsCost(
  cost: AdminUsageProvidedCost | null,
  previous: AdminUsageProvidedCost | null,
): cost is AdminUsageProvidedCost {
  return cost !== null && (cost.requests > 0 || (previous?.requests ?? 0) > 0);
}

export function Headline({
  summary,
  previous,
  cost,
  previousCost,
  filters,
}: {
  summary: AdminUsageAggregate;
  previous: AdminUsageAggregate | null;
  cost: AdminUsageProvidedCost | null;
  previousCost: AdminUsageProvidedCost | null;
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
            note={cached === null ? null : `${Math.round(cached * 100)}% cached`}
          />
        );
      })}
      {showsCost(cost, previousCost) && (
        <Tile
          label="Estimated cost"
          hint={costHint(cost)}
          display={formatUsd(cost.cost_microusd)}
          exact={formatUsd(cost.cost_microusd, { precise: true })}
          change={
            previousCost
              ? changeReading(cost.cost_microusd, previousCost.cost_microusd, formatUsd)
              : null
          }
          before={previousCost ? formatUsd(previousCost.cost_microusd) : null}
          earlier={earlier}
          note="provided models"
        />
      )}
    </dl>
  );
}

/** One headline number, its change from the window before, and a note beside the change. */
function Tile({
  label,
  hint,
  display,
  exact,
  change,
  before,
  earlier,
  note,
}: {
  label: string;
  hint: string;
  display: string;
  exact: string | null;
  change: ChangeReading | null;
  before: string | null;
  earlier: string;
  note: string | null;
}) {
  const percent = change?.absolute && change.percent ? ` (${change.percent})` : '';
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
      {/* The note goes under the change where the two do not fit on one line. */}
      <dd className="mt-0.5 flex min-h-4 flex-wrap gap-x-2 text-xs leading-4 tabular-nums text-gray-500 dark:text-gray-400">
        {change && before !== null && (
          <span className="whitespace-nowrap" title={`${capitalize(earlier)}: ${before}${percent}`}>
            {change.text}
            <span className="sr-only">
              {change.absolute ? ` in the ${earlier}` : ` from the ${earlier}`}
            </span>
          </span>
        )}
        {note !== null && <span className="whitespace-nowrap">{note}</span>}
      </dd>
    </div>
  );
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
