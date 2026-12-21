'use client';

// The Usage page's two rankings, Users and Models: each ranked group with its
// turns, tokens and share of the selection, an account's status where it can
// no longer run agents, and the provided models' estimated cost where the
// deployment has any. Each list downloads as CSV with the numbers it shows.

import Link from 'next/link';

import type {
  AdminUsageAccount,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
} from '@/lib/api/adminUsage';
import { formatUsd, formatUsdCost } from '@/lib/money';
import { saveFile } from '@/lib/saveFile';

import { useAccountNames } from '../accountNames';
import { number } from '../shared';
import { adminUserHref } from '../userHref';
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

/** A pill per tone, the colors People's status pills use. */
const PILLS: Record<StatusTone, string> = {
  info: 'bg-status-info/10 text-status-info ring-status-info/25',
  warning: 'bg-status-warning/10 text-status-warning ring-status-warning/25',
  error: 'bg-status-error/10 text-status-error ring-status-error/25',
  neutral: 'bg-surface-muted text-muted ring-border',
};

// Room for two links in both rankings, so their columns line up when stacked.
const LINKS = 'w-11';

interface RankingProps {
  title: string;
  noun: RankedNoun;
  dimension: RankedDimension;
  breakdown: AdminUsageBreakdown;
  whole: AdminUsageAggregate;
  filters: AdminUsageFilters;
  /** The ranked accounts' states; the Users ranking only. */
  accounts?: Record<string, AdminUsageAccount>;
  /** The estimated provided-model cost column, or null to leave it out. */
  costs: RankedCosts | null;
  /** What the cost column counts, on its heading. */
  costHint: string;
  onNarrow: (dimension: RankedDimension, key: string) => void;
}

export function Ranking(props: RankingProps) {
  const { title, noun, dimension, breakdown, filters, onNarrow } = props;
  const rows = rankingRows(breakdown, noun);
  const headingId = `ranking-${dimension}`;
  // A user is an account id; show the account's name, as Admin → Users does.
  const nameOf = useAccountNames(dimension === 'user_id' ? rows.map((row) => row.key) : []);
  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <div className="flex items-center gap-2 px-2 pb-1 text-xs text-gray-500 dark:text-gray-400">
        <h3 id={headingId} className="min-w-0 flex-1 font-medium text-gray-900 dark:text-gray-100">
          {title}
        </h3>
        <span className="hidden w-20 shrink-0 sm:block" />
        <span className="w-12 shrink-0 text-right">Turns</span>
        <span className="w-20 shrink-0 text-right">Tokens</span>
        {props.costs && (
          <span className="hidden w-20 shrink-0 text-right sm:block" title={props.costHint}>
            Est. cost
          </span>
        )}
        <span className={`${LINKS} shrink-0`} />
      </div>
      <ul>
        {rows.map((row) => {
          const identity = row.key !== null && row.key.length <= MAX_FILTER_LENGTH ? row.key : null;
          return (
            <RankRow
              key={row.rest ? 'other' : (row.key ?? 'unknown')}
              row={row}
              name={(dimension === 'user_id' && row.key !== null && nameOf(row.key)) || row.name}
              ranking={props}
              identity={identity}
              narrowed={!row.rest && filters[dimension] === row.key}
              href={row.rest ? null : runsHref(filters, { dimension, value: row.key })}
              onNarrow={(key) => onNarrow(dimension, key)}
            />
          );
        })}
      </ul>
      {rows.length === 0 ? (
        <p className="px-2 py-2 text-sm text-gray-500 dark:text-gray-400">No {noun}s.</p>
      ) : (
        <DownloadRows ranking={props} rows={rows} />
      )}
    </section>
  );
}

/** Why a row offers no filter, said in its tooltip rather than left unexplained. */
function unfilterable(row: RankingRow, noun: RankedNoun, ranked: number): string {
  if (row.rest) {
    return `The ${noun}s after the first ${ranked}, added together; they are not one filter.`;
  }
  return row.key === null
    ? `An unknown ${noun} cannot be filtered by.`
    : 'Too long to filter by exactly. It is still counted.';
}

/** A row's numbers in its tooltip: `3 turns · 30,413 tokens reported · 75% of the selection`. */
function rowDetail(usage: AdminUsageAggregate, tokens: number | null, part: number): string {
  return [
    `${number(usage.run_count)} turn${usage.run_count === 1 ? '' : 's'}`,
    tokens === null
      ? 'no usage reported yet'
      : `${number(tokens)} token${tokens === 1 ? '' : 's'} reported`,
    `${Math.round(part * 100)}% of the selection`,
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
  /** The row's name on the page: an account's name where it is known. */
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
    <li
      className="group relative flex min-h-9 items-center gap-2 rounded-md px-2 py-1.5 transition-colors hover:bg-gray-100 dark:hover:bg-gray-900"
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
      <RowName
        name={name}
        muted={row.rest}
        identity={narrowed ? null : identity}
        status={status}
        onNarrow={onNarrow}
      />
      <span className="hidden h-1 w-20 shrink-0 overflow-hidden rounded-full bg-gray-200 sm:block dark:bg-white/10">
        <span
          className="block h-full rounded-full bg-gray-500 dark:bg-white/40"
          style={{ width: `${part * 100}%` }}
        />
      </span>
      <span className="w-12 shrink-0 text-right text-[13px] tabular-nums text-gray-500 dark:text-gray-400">
        {number(usage.run_count)}
      </span>
      <span
        className="w-20 shrink-0 text-right text-[13px] tabular-nums text-gray-900 dark:text-gray-100"
        title={tokens === null ? undefined : number(tokens)}
      >
        {compactCount(tokens)}
      </span>
      {ranking.costs && (
        <span className="hidden w-20 shrink-0 text-right text-[13px] tabular-nums text-gray-500 sm:block dark:text-gray-400">
          {cost === undefined ? '—' : formatUsdCost(cost)}
        </span>
      )}
      <RowLinks
        name={name}
        account={account && row.key !== null ? adminUserHref(row.key) : null}
        activity={href}
      />
    </li>
  );
}

/** The row's name: a button that narrows the page to it, and the account's status after it. */
function RowName({
  name,
  muted,
  identity,
  status,
  onNarrow,
}: {
  name: string;
  muted: boolean;
  identity: string | null;
  status: { label: string; tone: StatusTone } | null;
  onNarrow: (key: string) => void;
}) {
  // A long user or model name wraps rather than being cut off.
  const text = `min-w-0 text-left text-[13px] [overflow-wrap:anywhere] ${
    muted ? 'text-gray-500 dark:text-gray-400' : 'font-mono text-gray-900 dark:text-gray-100'
  }`;
  return (
    <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-0.5">
      {identity !== null ? (
        <button
          type="button"
          onClick={() => onNarrow(identity)}
          className={`${text} after:absolute after:inset-0 after:rounded-md focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-crimson`}
          aria-label={`Show only ${name}`}
        >
          {name}
        </button>
      ) : (
        <span className={text}>{name}</span>
      )}
      {status && (
        <span
          className={`inline-flex items-center rounded-full px-2 py-px text-[12px] font-medium ring-1 ring-inset ${PILLS[status.tone]}`}
        >
          {status.label}
        </span>
      )}
    </span>
  );
}

const ROW_LINK =
  'relative z-10 rounded p-0.5 text-muted opacity-0 transition-opacity hover:text-gray-900 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-crimson group-hover:opacity-100 dark:hover:text-gray-100';

/** The row's links, shown on hover and focus: its account, then its turns in Activity. */
function RowLinks({
  name,
  account,
  activity,
}: {
  name: string;
  account: string | null;
  activity: string | null;
}) {
  return (
    <span className={`flex ${LINKS} shrink-0 justify-end gap-1`}>
      {account && (
        <Link
          href={account}
          prefetch={false}
          aria-label={`Open the account of ${name}`}
          title="Open account"
          className={ROW_LINK}
        >
          <PersonIcon />
        </Link>
      )}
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
 * The ranking as a CSV file. The page reads only the largest groups, so when
 * it combined the rest into Other, the button says the file has the rows shown.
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
    <div className="mt-1 flex justify-end">
      <button
        type="button"
        className="ui-button ui-button-ghost min-h-11"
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

function PersonIcon() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" className="h-3.5 w-3.5">
      <circle cx="8" cy="5.5" r="2.5" strokeWidth={1.5} />
      <path
        strokeWidth={1.5}
        strokeLinecap="round"
        d="M3 13.5c.8-2.3 2.7-3.5 5-3.5s4.2 1.2 5 3.5"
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
