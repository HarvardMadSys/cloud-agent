'use client';

// The relay records cost by whole UTC day, so the cost's change is from as many whole UTC days
// before its own, not from the previous window.

import { Fragment } from 'react';

import { Bone } from '@/components/ui/Bone';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { cachedShare, formatShare } from '@/lib/api/usagePresent';
import type {
  AdminUsageAggregate,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { formatUsd } from '@/lib/money';

import { number } from '../shared';
import {
  changeReading,
  dayRange,
  hasNoPrice,
  metricDisplay,
  metricValue,
  previousDaysName,
  previousLabel,
  shortUsd,
  type ChangeReading,
  type UsageMetric,
} from './dashboard';
import { FittedFigure } from './FittedFigure';

const HEADLINE: { metric: UsageMetric; label: string; hint: string }[] = [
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

/** Below it a cost with its cents fits a strip of any width. */
const HUNDRED_THOUSAND_DOLLARS = 100_000_000_000;

/** What of the cost is not known, in the words of its explanation. */
function priceNote({ requests, unpriced_requests: unpriced }: AdminUsageProvidedCost): string[] {
  if (!unpriced) return [];
  if (unpriced === requests) return ['No price is listed for the models these requests were for.'];
  return [
    unpriced === 1
      ? '1 request was for a model without a listed price and adds nothing.'
      : `${number(unpriced)} requests were for models without a listed price and add nothing.`,
  ];
}

const COST_NOTES = ['provided models', 'whole UTC days'];
const CACHED_NOTES = ['00% cached'];

/** A line ends between two parts, and after the dot. */
const DOT = '\u00a0·';
const together = (words: string) => words.replaceAll(' ', '\u00a0');

/**
 * What stands under a figure has the room of all that can: a turn may have reported nothing from
 * a cache, or have none before it to compare with, and only the answer tells.
 */
const ROOM =
  'grid min-h-5 tabular-nums before:invisible before:[grid-area:1/1] before:content-[attr(data-room)] [&>*]:[grid-area:1/1]';

function roomFor(earlier: string, notes: string[]): string {
  return [`+00% from the ${together(earlier)}`, ...notes.map(together)].join(`${DOT} `);
}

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
    ...priceNote(cost),
  ].join(' ');
}

/**
 * Only where the relay recorded provided-model requests, on its days or the days it is compared
 * with.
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
    <StatStrip label="Totals">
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
            notes={cached === null ? [] : [`${formatShare(cached)} cached`]}
            room={metric === 'tokens_in' ? CACHED_NOTES : []}
          />
        );
      })}
      {showsCost(cost) && <CostTile cost={cost} />}
    </StatStrip>
  );
}

function CostTile({ cost }: { cost: AdminUsageProvidedCost }) {
  const { cost_microusd: microusd, requests, previous } = cost;
  const unknown = hasNoPrice(cost);
  const change = changeReading(microusd, previous.cost_microusd, formatUsd);
  return (
    <Tile
      label="Estimated cost"
      hint={costHint(cost)}
      display={unknown ? '—' : formatUsd(microusd)}
      short={microusd < HUNDRED_THOUSAND_DOLLARS ? undefined : shortUsd(microusd)}
      exact={unknown ? null : formatUsd(microusd, { precise: true })}
      change={unknown || hasNoPrice(previous) ? null : change}
      before={formatUsd(previous.cost_microusd)}
      earlier={previousDaysName(previous)}
      days={dayRange(previous.first_day, previous.last_day)}
      notes={
        unknown
          ? [`${number(requests)} request${requests === 1 ? '' : 's'}, no price`, ...COST_NOTES]
          : COST_NOTES
      }
      // The words without a price stand in the place of the comparison, which is longer.
      room={COST_NOTES}
    />
  );
}

function Tile({
  label,
  hint,
  display,
  short = display,
  exact,
  change,
  before,
  earlier,
  days,
  notes,
  room,
}: {
  label: string;
  hint: string;
  display: string;
  /** For a strip with no room for it. */
  short?: string;
  exact: string | null;
  change: ChangeReading | null;
  before: string | null;
  /** The window the change is from: `previous 7 days`. */
  earlier: string;
  /** Its days, where its name leaves them out: in the tooltip, and to a screen reader. */
  days?: string;
  notes: string[];
  /** The notes that its place is kept for. */
  room: string[];
}) {
  const relative = change?.absolute && change.relative ? ` (${change.relative})` : '';
  const named = days ? `${earlier}, ${days}` : earlier;
  const compared = change && before !== null;
  return (
    <Stat
      label={<span title={hint}>{label}</span>}
      value={
        <span
          title={exact !== null && exact !== short ? exact : undefined}
          className="whitespace-nowrap"
        >
          <FittedFigure room="headline" full={display} short={short} />
        </span>
      }
      note={
        <span data-room={roomFor(earlier, room)} className={ROOM}>
          <span>
            {compared && (
              <span title={`${capitalize(named)}: ${before}${relative}`}>
                {change.text}
                <span>
                  {change.absolute ? ' in the ' : ' from the '}
                  <span className="whitespace-nowrap">{earlier}</span>
                  {days && <span className="sr-only">, {days}</span>}
                </span>
              </span>
            )}
            {compared && notes.length > 0 && `${DOT} `}
            {notes.map((note, at) => (
              <Fragment key={note}>
                {at > 0 && ' '}
                <span className="inline-block">
                  {note}
                  {at < notes.length - 1 && DOT}
                </span>
              </Fragment>
            ))}
          </span>
        </span>
      }
    />
  );
}

/** The strip while it is read. */
export function HeadlineOutline({ filters }: { filters: AdminUsageFilters }) {
  const earlier = previousLabel(filters);
  return (
    <StatStrip>
      {HEADLINE.map(({ metric, label }) => (
        <OutlineTile
          key={metric}
          label={label}
          earlier={earlier}
          room={metric === 'tokens_in' ? CACHED_NOTES : []}
        />
      ))}
      {/* Only the answer tells whether there is a cost. */}
      <OutlineTile
        label={null}
        earlier={earlier.replace(/ (days?)$/, ' UTC $1')}
        room={COST_NOTES}
      />
    </StatStrip>
  );
}

function OutlineTile({
  label,
  earlier,
  room,
}: {
  label: string | null;
  earlier: string;
  room: string[];
}) {
  return (
    <Stat
      label={label ?? <OutlineLine className="h-5" bone="h-3 w-20" />}
      value={<OutlineLine className="h-7" bone="h-4 w-16" />}
      note={
        <span data-room={roomFor(earlier, room)} className={ROOM}>
          <Bone className="mt-1 h-3 w-28 max-w-full" />
        </span>
      }
    />
  );
}

function OutlineLine({ className, bone }: { className: string; bone: string }) {
  return (
    <span className={`flex items-center ${className}`}>
      <Bone className={bone} />
    </span>
  );
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
