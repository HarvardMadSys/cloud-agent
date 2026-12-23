'use client';

import Link from 'next/link';

import { formatShare } from '@/components/features/settings/usagePresent';
import type {
  AdminUsageAccount,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
} from '@/lib/api/adminUsage';
import { formatUsd, formatUsdCost } from '@/lib/money';
import { saveFile } from '@/lib/saveFile';
import { EmptyState } from '@/components/ui/EmptyState';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';

import { AccountName, useAccountNames } from '../accountNames';
import { Meter, Status, type StatusTone as DotTone } from '../console';
import { number } from '../shared';
import { compactCount, reportedTokens, share } from './dashboard';
import { MAX_FILTER_LENGTH, runsHref } from './present';
import {
  accountStatus,
  rankingCsv,
  rankingFileName,
  rankingRows,
  type RankedCosts,
  type RankedNoun,
  type RankingRow,
  type StatusTone,
} from './rows';

export type RankedDimension = 'user_id' | 'model';

const DOTS: Record<StatusTone, DotTone> = {
  info: 'active',
  warning: 'warning',
  error: 'bad',
  neutral: 'off',
};

// Two rankings sit side by side, so a cell is padded less than a full-width table's.
const HEAD = `${DATA_TH} !px-2`;
const CELL = `${DATA_TD} !px-2`;
const FIGURE = `${CELL} ${NUMERIC} whitespace-nowrap`;
const WIDE_ONLY = 'hidden sm:table-cell';

interface RankingProps {
  title: string;
  noun: RankedNoun;
  dimension: RankedDimension;
  breakdown: AdminUsageBreakdown;
  whole: AdminUsageAggregate;
  filters: AdminUsageFilters;
  accounts?: Record<string, AdminUsageAccount>;
  costs: RankedCosts | null;
  costHint: string;
  onNarrow: (dimension: RankedDimension, key: string) => void;
}

export function Ranking(props: RankingProps) {
  const { title, noun, dimension, breakdown, filters, onNarrow } = props;
  const rows = rankingRows(breakdown, noun);
  const headingId = `ranking-${dimension}`;
  const nameOf = useAccountNames(dimension === 'user_id' ? rows.map((row) => row.key) : []);
  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <h3 id={headingId} className="sr-only">
        {title}
      </h3>
      {/* Fixed columns that fit any width. Positioned, to hold the labels for screen readers. */}
      <div className="relative">
        <table className={`${DATA_TABLE} table-fixed`}>
          <thead>
            <tr>
              <th scope="col" className={`${HEAD} !text-foreground`}>
                {title}
              </th>
              <th scope="col" className={`${HEAD} ${WIDE_ONLY} w-16`}>
                <span className="sr-only">Share of the selection</span>
              </th>
              <th scope="col" className={`${HEAD} ${NUMERIC} w-14`}>
                Turns
              </th>
              <th scope="col" className={`${HEAD} ${NUMERIC} w-16`}>
                Tokens
              </th>
              {props.costs && (
                <th
                  scope="col"
                  className={`${HEAD} ${NUMERIC} ${WIDE_ONLY} w-[5.25rem]`}
                  title={props.costHint}
                >
                  Est. cost
                </th>
              )}
              <th scope="col" className={`${DATA_TH} w-6 !px-0`}>
                <span className="sr-only">Activity</span>
              </th>
            </tr>
          </thead>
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
                  href={row.rest ? null : runsHref(filters, { dimension, value: row.key })}
                  onNarrow={(key) => onNarrow(dimension, key)}
                />
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.length === 0 ? (
        <EmptyState className="px-2 py-2 text-sm">No {noun}s.</EmptyState>
      ) : (
        <DownloadRows ranking={props} rows={rows} />
      )}
    </section>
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

function rowDetail(usage: AdminUsageAggregate, tokens: number | null, part: number): string {
  return [
    `${number(usage.run_count)} turn${usage.run_count === 1 ? '' : 's'}`,
    tokens === null
      ? 'no usage reported yet'
      : `${number(tokens)} token${tokens === 1 ? '' : 's'} reported`,
    `${formatShare(part)} of the selection`,
  ].join(' · ');
}

function RankRow({
  row,
  name,
  ranking,
  identity,
  narrowed,
  href,
  onNarrow,
}: {
  row: RankingRow;
  name: string;
  ranking: RankingProps;
  identity: string | null;
  narrowed: boolean;
  href: string | null;
  onNarrow: (key: string) => void;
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
      className={`group ${DATA_ROW}`}
      title={[
        name,
        identity !== name ? identity : null,
        status?.label,
        rowDetail(usage, tokens, part),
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
          identity={narrowed ? null : identity}
          status={status}
          onNarrow={onNarrow}
        />
      </th>
      <td className={`${CELL} ${WIDE_ONLY}`}>
        <Meter share={part} className="w-12" />
      </td>
      <td className={`${FIGURE} text-secondary`}>{number(usage.run_count)}</td>
      <td
        className={`${FIGURE} text-foreground`}
        title={tokens === null ? undefined : number(tokens)}
      >
        {compactCount(tokens)}
      </td>
      {ranking.costs && (
        <td className={`${FIGURE} ${WIDE_ONLY} text-muted`}>
          {cost === undefined ? '—' : formatUsdCost(cost)}
        </td>
      )}
      <td className={`${DATA_TD} !px-0`}>
        <RowLinks name={name} activity={href} />
      </td>
    </tr>
  );
}

function RowName({
  name,
  account,
  muted,
  identity,
  status,
  onNarrow,
}: {
  name: string;
  account: string | null;
  muted: boolean;
  identity: string | null;
  status: { label: string; tone: StatusTone } | null;
  onNarrow: (key: string) => void;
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
          onClick={() => onNarrow(identity)}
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
          <Status tone={DOTS[status.tone]}>{status.label}</Status>
        </span>
      )}
    </span>
  );
}

const ROW_LINK =
  'relative z-10 rounded p-0.5 text-muted opacity-0 transition-opacity hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus group-hover:opacity-100';

function RowLinks({ name, activity }: { name: string; activity: string | null }) {
  return (
    <span className="flex w-5 justify-end">
      {activity && (
        <Link
          href={activity}
          prefetch={false}
          aria-label={`Open ${name} in Activity`}
          title="Open in Activity"
          className={ROW_LINK}
        >
          <ArrowIcon />
        </Link>
      )}
    </span>
  );
}

/**
 * The page reads only the largest groups, so when it combined the rest into Other the button says
 * the file has the rows shown.
 */
function DownloadRows({ ranking, rows }: { ranking: RankingProps; rows: RankingRow[] }) {
  const { noun, breakdown, filters } = ranking;
  const complete = breakdown.other === null;
  const plural = `${noun}s`;
  const label = complete ? `Download ${plural} as CSV` : `Download shown ${plural} as CSV`;
  const shown = number(breakdown.groups.length);
  const rest = number(breakdown.group_count - breakdown.groups.length);
  const title = complete
    ? `Every ${noun} in this selection, with the numbers shown.`
    : `The ${shown} ${plural} shown, and Other adding up the other ${rest}. The page reads only the largest ${plural}.`;
  function download() {
    const text = rankingCsv({
      noun,
      rows,
      whole: ranking.whole,
      accounts: ranking.accounts,
      costs: ranking.costs,
    });
    saveFile(new Blob([text], { type: 'text/csv;charset=utf-8' }), rankingFileName(noun, filters));
  }
  return (
    <div className="mt-2">
      <button
        type="button"
        className="ui-button ui-button-ghost text-secondary"
        title={title}
        onClick={download}
      >
        <DownloadIcon />
        {label}
      </button>
    </div>
  );
}

export function ArrowIcon() {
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

function DownloadIcon() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" className="h-3.5 w-3.5">
      <path
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M8 2.5v8M4.5 7 8 10.5 11.5 7M3 13.5h10"
      />
    </svg>
  );
}
