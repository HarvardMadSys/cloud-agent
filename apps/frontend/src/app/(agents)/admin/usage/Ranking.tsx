'use client';

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';

import { formatShare } from '@/lib/api/usagePresent';
import type {
  AdminUsageAccount,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
} from '@/lib/api/adminUsage';
import { formatUsd, formatUsdCost } from '@/lib/money';
import { saveFile } from '@/lib/saveFile';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { DownloadIcon } from '@/components/ui/icons';
import { Section } from '@/components/ui/Section';

import type { StatusTone } from '@/components/ui/StatusText';
import { compactCount } from '@/lib/metricFormat';
import { AccountName, useAccountNames } from '../accountNames';
import { Meter } from '../console';
import { number } from '../shared';
import { reportedTokens, share, shortUsd } from './dashboard';
import { FittedFigure } from './FittedFigure';
import { MAX_FILTER_LENGTH, runsHref } from './present';
import {
  accountStatus,
  rankingCsv,
  rankingFileName,
  rankingRows,
  type RankedCosts,
  type RankedNoun,
  type RankingRow,
  type ShareBase,
} from './rows';

export type RankedDimension = 'user_id' | 'model';

// Two rankings can sit side by side, so a cell is padded less than a full-width table's.
const EDGES = '[&>*:first-child]:!pl-0 [&>*:last-child]:!pr-0';
const HEAD = `${DATA_TH} !px-2`;
const CELL = `${DATA_TD} !px-2`;
const FIGURE = `${CELL} ${NUMERIC} whitespace-nowrap`;
/** The share and the cost have columns of their own from this width up, and stand under the name
 * below it. */
const RANKING = '[container-type:inline-size]';
const WIDE_ONLY = 'hidden [@container(min-width:30rem)]:table-cell';
const NARROW_ONLY = '[@container(min-width:30rem)]:hidden';
/** Wide enough for a figure in full where `FittedFigure` writes one. */
const TURNS_WIDTH = 'w-16 [@container(min-width:40rem)]:w-24';
const COST_WIDTH = 'w-[5.25rem] [@container(min-width:40rem)]:w-28';

const BASE: Record<ShareBase, string> = {
  selection: 'the selection',
  'all turns': 'all turns in this window',
};

/** The ground of the chosen row reaches out to a rail beside the table. */
const CHOSEN =
  'bg-surface-hover hover:!bg-surface-hover [&>th]:before:absolute [&>th]:before:inset-y-0 [&>th]:before:-left-2.5 [&>th]:before:w-2.5 [&>th]:before:border-l-2 [&>th]:before:border-foreground [&>th]:before:bg-surface-hover';

interface RankingProps {
  title: string;
  noun: RankedNoun;
  dimension: RankedDimension;
  breakdown: AdminUsageBreakdown;
  whole: AdminUsageAggregate;
  base: ShareBase;
  filters: AdminUsageFilters;
  accounts?: Record<string, AdminUsageAccount>;
  costs: RankedCosts | null;
  costHint: string;
  /** Some requests have no price. The answer does not say of which rows. */
  unpriced: boolean;
  /** The one that the page is held to, among all of them. */
  chosen: string | null;
  /** Null lets go of the one chosen. */
  onNarrow: (dimension: RankedDimension, key: string | null) => void;
}

export function Ranking(props: RankingProps) {
  const { title, noun, dimension, breakdown, filters, unpriced, onNarrow } = props;
  const rows = rankingRows(breakdown, noun);
  const nameOf = useAccountNames(dimension === 'user_id' ? rows.map((row) => row.key) : []);
  return (
    <Section
      title={title}
      about={
        unpriced &&
        `The estimated cost of a ${noun} leaves out requests without a price. It is a dash where none has one.`
      }
      ruled={false}
      actions={rows.length > 0 && <DownloadRows ranking={props} rows={rows} />}
      className={RANKING}
    >
      {rows.length === 0 ? (
        <EmptyState className="border-t border-border py-3 text-sm">No {noun}s.</EmptyState>
      ) : (
        // Fixed columns that fit any width. Positioned, to hold the labels for screen readers.
        <div className="relative">
          <table className={`${DATA_TABLE} table-fixed`}>
            <RankingHead
              noun={noun}
              base={props.base}
              costHint={props.costs ? props.costHint : null}
            />
            <tbody>
              {rows.map((row) => {
                const identity =
                  row.key !== null && row.key.length <= MAX_FILTER_LENGTH ? row.key : null;
                return (
                  <RankRow
                    key={row.rest ? 'other' : (row.key ?? 'unknown')}
                    row={row}
                    name={
                      (dimension === 'user_id' && row.key !== null && nameOf(row.key)) || row.name
                    }
                    ranking={props}
                    identity={identity}
                    narrowed={!row.rest && filters[dimension] === row.key}
                    chosen={!row.rest && props.chosen !== null && props.chosen === row.key}
                    href={row.rest ? null : runsHref(filters, { dimension, value: row.key })}
                    onNarrow={(key) => onNarrow(dimension, key)}
                  />
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

/** Without a hint there is no cost, and no column for it. */
function RankingHead({
  noun,
  base,
  costHint,
}: {
  noun: RankedNoun;
  base: ShareBase;
  costHint: string | null;
}) {
  return (
    <thead>
      <tr className={EDGES}>
        <th scope="col" className={HEAD}>
          {noun === 'user' ? 'User' : 'Model'}
        </th>
        <th scope="col" title={`Share of ${BASE[base]}`} className={`${HEAD} ${WIDE_ONLY} w-28`}>
          Share
        </th>
        <th scope="col" className={`${HEAD} ${NUMERIC} ${TURNS_WIDTH}`}>
          Turns
        </th>
        <th scope="col" className={`${HEAD} ${NUMERIC} w-[4.375rem]`}>
          Tokens
        </th>
        {costHint !== null && (
          <th
            scope="col"
            title={costHint}
            className={`${HEAD} ${NUMERIC} ${WIDE_ONLY} ${COST_WIDTH}`}
          >
            Est. cost
          </th>
        )}
        <th scope="col" className={`${DATA_TH} w-7 !px-0 [@media(pointer:coarse)]:w-11`}>
          <span className="sr-only">Activity</span>
        </th>
      </tr>
    </thead>
  );
}

/** A ranking while it is read. */
export function RankingOutline({ title, noun }: { title: string; noun: RankedNoun }) {
  return (
    <Section
      title={title}
      ruled={false}
      // As tall as the download is under a finger.
      actions={<span className="[@media(pointer:coarse)]:h-11" />}
      className={RANKING}
    >
      <table className={`${DATA_TABLE} table-fixed`}>
        <RankingHead noun={noun} base="selection" costHint={null} />
        <tbody>
          {['w-40', 'w-28', 'w-36', 'w-32', 'w-24'].map((width) => (
            <tr key={width} className={`h-11 ${EDGES}`}>
              {[width, null, 'w-6', 'w-9', 'w-0'].map((bone, column) => (
                <td key={column} className={`${CELL} ${bone ? '' : WIDE_ONLY}`}>
                  <Bone
                    className={`h-2.5 max-w-full ${bone ?? 'w-20'} ${column > 1 ? 'ml-auto' : ''}`}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

/** Why a row offers no filter, for its tooltip. */
function unfilterable(row: RankingRow, noun: RankedNoun, ranked: number): string {
  if (row.rest) {
    return `The ${noun}s after the first ${ranked}, added together; they are not one filter.`;
  }
  return row.key === null
    ? `An unknown ${noun} cannot be filtered by.`
    : 'Too long to filter by exactly. It is still counted.';
}

const HUNDRED_DOLLARS = 100_000_000;
const HUNDRED_THOUSAND_DOLLARS = 1000 * HUNDRED_DOLLARS;

/** What the cost column has room for. */
function columnCost(microusd: number): { full: string; short: string } {
  const exact = formatUsdCost(microusd);
  return {
    full: microusd < HUNDRED_THOUSAND_DOLLARS ? exact : shortUsd(microusd),
    short: microusd < HUNDRED_DOLLARS ? exact : shortUsd(microusd),
  };
}

function rowDetail(
  usage: AdminUsageAggregate,
  tokens: number | null,
  part: number,
  base: ShareBase,
): string {
  return [
    `${number(usage.run_count)} turn${usage.run_count === 1 ? '' : 's'}`,
    tokens === null
      ? 'no usage reported yet'
      : `${number(tokens)} token${tokens === 1 ? '' : 's'} reported`,
    `${formatShare(part)} of ${BASE[base]}`,
  ].join(' · ');
}

function RankRow({
  row,
  name,
  ranking,
  identity,
  narrowed,
  chosen,
  href,
  onNarrow,
}: {
  row: RankingRow;
  name: string;
  ranking: RankingProps;
  identity: string | null;
  narrowed: boolean;
  chosen: boolean;
  href: string | null;
  onNarrow: (key: string | null) => void;
}) {
  const { usage } = row;
  const tokens = reportedTokens(usage);
  const part = share(usage, ranking.whole);
  const account = row.key === null ? undefined : ranking.accounts?.[row.key];
  const status = accountStatus(account);
  const cost = row.key === null || row.rest ? undefined : ranking.costs?.byKey[row.key];
  const reason =
    identity === null ? unfilterable(row, ranking.noun, ranking.breakdown.groups.length) : null;
  return (
    <tr
      className={`group h-11 ${EDGES} ${DATA_ROW} ${chosen ? CHOSEN : ''}`}
      title={[
        name,
        identity !== name ? identity : null,
        status?.label,
        rowDetail(usage, tokens, part, ranking.base),
        cost === undefined ? null : `${formatUsd(cost, { precise: true })} estimated cost`,
        reason,
      ]
        .filter(Boolean)
        .join('\n')}
    >
      <th scope="row" className={`${CELL} relative text-left font-normal`}>
        <RowName
          name={name}
          account={ranking.dimension === 'user_id' && !row.rest ? row.key : null}
          muted={row.rest}
          identity={identity}
          pressed={narrowed || chosen}
          status={status}
          onNarrow={onNarrow}
        />
        <span className={`mt-0.5 block text-xs leading-4 tabular-nums text-muted ${NARROW_ONLY}`}>
          {formatShare(part)} share
          {cost === undefined ? null : `, ${formatUsdCost(cost)} est. cost`}
        </span>
      </th>
      <td className={`${CELL} ${WIDE_ONLY} whitespace-nowrap tabular-nums text-secondary`}>
        <Meter share={part} />
        <span className="ml-2">{formatShare(part)}</span>
      </td>
      <td className={`${FIGURE} text-secondary`}>
        <FittedFigure full={number(usage.run_count)} short={compactCount(usage.run_count)} />
      </td>
      <td
        className={`${FIGURE} text-foreground`}
        title={tokens === null ? undefined : number(tokens)}
      >
        {compactCount(tokens)}
      </td>
      {ranking.costs && (
        <td className={`${FIGURE} ${WIDE_ONLY} text-muted`}>
          {cost === undefined ? '—' : <FittedFigure {...columnCost(cost)} />}
        </td>
      )}
      <td className={`${DATA_TD} !p-0`}>
        <RowLink name={name} activity={href} />
      </td>
    </tr>
  );
}

function RowName({
  name,
  account,
  muted,
  identity,
  pressed,
  status,
  onNarrow,
}: {
  name: string;
  account: string | null;
  muted: boolean;
  identity: string | null;
  pressed: boolean;
  status: { label: string; tone: StatusTone } | null;
  onNarrow: (key: string | null) => void;
}) {
  const text = `min-w-0 text-left [overflow-wrap:anywhere] ${
    muted ? 'text-sm text-secondary' : 'font-mono text-xs text-foreground'
  }`;
  const narrow = account === null ? text : 'absolute inset-0 rounded-md';
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
      {account !== null && (
        <AccountName id={account} withState={false} className="relative z-10 text-sm" />
      )}
      {identity !== null ? (
        <button
          type="button"
          aria-pressed={pressed}
          data-ranked={identity}
          onClick={() => onNarrow(pressed ? null : identity)}
          className={`${narrow} after:absolute after:inset-0 after:rounded-md focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-focus`}
          aria-label={`Show only ${name}`}
        >
          {account === null && name}
        </button>
      ) : (
        account === null && <span className={text}>{name}</span>
      )}
      {status && (
        <span className="whitespace-nowrap text-xs">
          <StatusText tone={status.tone}>{status.label}</StatusText>
        </span>
      )}
    </span>
  );
}

/** Seen with the row's pointer or focus, and always under a finger, which has neither. */
const ROW_LINK =
  'relative z-10 flex h-7 w-7 items-center justify-center rounded text-muted opacity-0 transition-opacity hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus group-hover:opacity-100 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 [@media(pointer:coarse)]:opacity-100';

function RowLink({ name, activity }: { name: string; activity: string | null }) {
  if (!activity) return null;
  return (
    <Link
      href={activity}
      prefetch={false}
      aria-label={`Open ${name} in Activity`}
      title="Open in Activity"
      className={ROW_LINK}
    >
      <ArrowIcon />
    </Link>
  );
}

/**
 * The page reads only the largest groups, so when it combined the rest into Other the button says
 * the file has the rows shown.
 */
function DownloadRows({ ranking, rows }: { ranking: RankingProps; rows: RankingRow[] }) {
  const { noun, breakdown, filters, base } = ranking;
  const complete = breakdown.other === null;
  const plural = `${noun}s`;
  const label = complete ? `Download ${plural} as CSV` : `Download shown ${plural} as CSV`;
  const shown = number(breakdown.groups.length);
  const rest = number(breakdown.group_count - breakdown.groups.length);
  const title = complete
    ? `Every ${noun} in this ${base === 'selection' ? base : 'window'}, with the numbers shown.`
    : `The ${shown} ${plural} shown, and Other adding up the other ${rest}. The page reads only the largest ${plural}.`;
  function download() {
    const text = rankingCsv({
      noun,
      rows,
      whole: ranking.whole,
      accounts: ranking.accounts,
      costs: ranking.costs,
      base,
    });
    saveFile(new Blob([text], { type: 'text/csv;charset=utf-8' }), rankingFileName(noun, filters));
  }
  return (
    <Button
      look="ghost"
      size="sm"
      className="!px-2"
      aria-label={label}
      title={title}
      onClick={download}
    >
      <DownloadIcon size={14} />
      CSV
    </Button>
  );
}

function ArrowIcon() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" className="h-3.5 w-3.5">
      <path
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M3 8h9.5M8.5 4l4 4-4 4"
      />
    </svg>
  );
}
