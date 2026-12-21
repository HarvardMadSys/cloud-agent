// The rows of the Usage page's Users and Models rankings, as the page lists
// them and as the CSV download holds them: one per ranked group, then the rest
// added together. Built once here so the file has the numbers the list shows.
//
// Separate from `Ranking.tsx` because the download and the list must agree,
// and tested directly rather than only through the rendered page.

import type {
  AdminUsageAccount,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';

import { number } from '../shared';
import { reportedTokens, share } from './dashboard';

export type RankedNoun = 'user' | 'model';

export interface RankingRow {
  /** The group's complete key; null for an unknown model and for the rest. */
  key: string | null;
  name: string;
  usage: AdminUsageAggregate;
  /** The groups after the ranked ones, added together: not one filter. */
  rest: boolean;
}

/** A ranking's rows: each ranked group, then `Other` when the API combined the rest. */
export function rankingRows(breakdown: AdminUsageBreakdown, noun: RankedNoun): RankingRow[] {
  const rows: RankingRow[] = breakdown.groups.map((group) => ({
    key: group.key,
    name: group.key ?? `Unknown ${noun}`,
    usage: group.usage,
    rest: false,
  }));
  if (breakdown.other) {
    const others = breakdown.group_count - breakdown.groups.length;
    rows.push({
      key: null,
      name: `Other · ${number(others)} ${noun}${others === 1 ? '' : 's'}`,
      usage: breakdown.other.usage,
      rest: true,
    });
  }
  return rows;
}

export type StatusTone = 'info' | 'warning' | 'error' | 'neutral';

/**
 * What People says about an account that cannot run agents now, in its words
 * and its pill's tone there. Null for an account that can, and for an owner
 * with no account here. The account's own state comes first: suspending or
 * deleting an account withdraws its access too.
 */
export function accountStatus(
  account: AdminUsageAccount | undefined,
): { label: string; tone: StatusTone } | null {
  if (!account) return null;
  if (account.status === 'suspended') {
    return { label: accountAdminEn['adminAccounts.state.suspended'], tone: 'warning' };
  }
  if (account.status === 'deleted') {
    return { label: accountAdminEn['adminAccounts.state.deleted'], tone: 'neutral' };
  }
  if (account.admission === 'revoked') {
    return { label: accountAdminEn['adminAccounts.filter.revoked'], tone: 'error' };
  }
  if (account.admission === 'pending') {
    return { label: accountAdminEn['adminAccounts.filter.pending'], tone: 'info' };
  }
  if (account.admission === 'rejected') {
    return { label: accountAdminEn['adminAccounts.filter.rejected'], tone: 'error' };
  }
  return null;
}

/** An account's status in the download: its badge's words, `Active`, or empty for no account. */
function statusText(account: AdminUsageAccount | undefined): string {
  if (!account) return '';
  return accountStatus(account)?.label ?? accountAdminEn['adminAccounts.state.active'];
}

/** Micro-dollars as exact dollars, for a spreadsheet: `1.250000`. */
function dollars(microusd: number): string {
  const whole = Math.trunc(microusd / 1_000_000);
  return `${whole}.${String(microusd - whole * 1_000_000).padStart(6, '0')}`;
}

/**
 * A ranking's estimated provided-model cost column: each ranked key's cost,
 * and the whole UTC days it covers, which the relay records instead of the
 * window the other columns count.
 */
export interface RankedCosts {
  byKey: Record<string, number>;
  firstDay: string;
  lastDay: string;
}

/** The relay's record as one ranking's cost column. */
export function rankedCosts(cost: AdminUsageProvidedCost, noun: RankedNoun): RankedCosts {
  return {
    byKey: noun === 'user' ? cost.by_user : cost.by_model,
    firstDay: cost.first_day,
    lastDay: cost.last_day,
  };
}

/** The cost column's header. Its UTC days can start before the window and end after it. */
function costHeader({ firstDay, lastDay }: RankedCosts): string {
  const days = firstDay === lastDay ? `day ${firstDay}` : `days ${firstDay} to ${lastDay}`;
  return `Estimated cost of provided models (USD) over the whole UTC ${days}`;
}

type Cell = string | number | null;

/**
 * One CSV field. A field a spreadsheet would read as a formula gets a leading
 * apostrophe: a model or account name is not the page's to vouch for.
 */
function field(value: Cell): string {
  if (value === null) return '';
  let text = String(value);
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

interface RankingFile {
  noun: RankedNoun;
  rows: RankingRow[];
  whole: AdminUsageAggregate;
  /** The ranked accounts' states, for the Users ranking. */
  accounts?: Record<string, AdminUsageAccount>;
  /** The estimated provided-model cost column, when the page shows it. */
  costs?: RankedCosts | null;
}

/**
 * A ranking as CSV: a header row, then every row the list shows, `Other`
 * included, with the exact numbers behind the shortened ones on screen.
 */
export function rankingCsv({ noun, rows, whole, accounts, costs }: RankingFile): string {
  const users = noun === 'user';
  const header: Cell[] = [
    users ? 'User' : 'Model',
    ...(users ? ['Account status'] : []),
    'Turns',
    'Tokens',
    'Input tokens',
    'Output tokens',
    'Share of selection (%)',
    ...(costs ? [costHeader(costs)] : []),
  ];
  const lines = rows.map((row): Cell[] => {
    const cost = costs && row.key !== null && !row.rest ? costs.byKey[row.key] : undefined;
    return [
      row.name,
      ...(users ? [row.key === null ? '' : statusText(accounts?.[row.key])] : []),
      row.usage.run_count,
      reportedTokens(row.usage),
      row.usage.totals?.tokens_in ?? null,
      row.usage.totals?.tokens_out ?? null,
      Math.round(share(row.usage, whole) * 100),
      ...(costs ? [cost === undefined ? null : dollars(cost)] : []),
    ];
  });
  return `${[header, ...lines].map((line) => line.map(field).join(',')).join('\r\n')}\r\n`;
}

/** `usage-users-2026-09-03-to-2026-09-10.csv`: the ranking and its window's UTC days. */
export function rankingFileName(noun: RankedNoun, filters: AdminUsageFilters): string {
  const day = (value: string | undefined) => {
    const time = Date.parse(value ?? '');
    return Number.isFinite(time) ? new Date(time).toISOString().slice(0, 10) : 'window';
  };
  return `usage-${noun}s-${day(filters.since)}-to-${day(filters.until)}.csv`;
}
