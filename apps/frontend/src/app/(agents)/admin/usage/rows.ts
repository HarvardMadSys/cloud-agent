import type { StatusTone } from '@/components/ui/StatusText';
// The page's rows and the CSV download's, built once so that they agree.

import type {
  AdminUsageAccount,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageDayCost,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';

import { csvCell } from '../csv';
import { number } from '../shared';
import { reportedTokens, share } from './dashboard';

export type RankedNoun = 'user' | 'model';

export interface RankingRow {
  /** Null for an unknown model and for the rest. */
  key: string | null;
  name: string;
  usage: AdminUsageAggregate;
  /** The groups after the ranked ones, added together: not one filter. */
  rest: boolean;
}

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

/**
 * What People says about an account that cannot run agents now. The account's own state comes
 * first: suspending or closing one withdraws its access too.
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
    return { label: accountAdminEn['adminAccounts.filter.pending'], tone: 'warning' };
  }
  if (account.admission === 'rejected') {
    return { label: accountAdminEn['adminAccounts.filter.rejected'], tone: 'error' };
  }
  return null;
}

function statusText(account: AdminUsageAccount | undefined): string {
  if (!account) return '';
  return accountStatus(account)?.label ?? accountAdminEn['adminAccounts.state.active'];
}

/** Exact dollars, for a spreadsheet: `1.250000`. */
function dollars(microusd: number): string {
  const whole = Math.trunc(microusd / 1_000_000);
  return `${whole}.${String(microusd - whole * 1_000_000).padStart(6, '0')}`;
}

/** Null from a server older than this page, which does not send them. */
export function costsByDay(cost: AdminUsageProvidedCost): AdminUsageDayCost[] | null {
  const days: AdminUsageDayCost[] | undefined = cost.by_day;
  return days ?? null;
}

/** Each ranked key's cost, and the whole UTC days the relay recorded it over. */
export interface RankedCosts {
  byKey: Record<string, number>;
  firstDay: string;
  lastDay: string;
}

export function rankedCosts(cost: AdminUsageProvidedCost, noun: RankedNoun): RankedCosts {
  return {
    byKey: noun === 'user' ? cost.by_user : cost.by_model,
    firstDay: cost.first_day,
    lastDay: cost.last_day,
  };
}

/** Its UTC days can start before the window and end after it. */
function costHeader({ firstDay, lastDay }: RankedCosts): string {
  const days = firstDay === lastDay ? `day ${firstDay}` : `days ${firstDay} to ${lastDay}`;
  return `Estimated cost of provided models (USD) over the whole UTC ${days}`;
}

type Cell = string | number | null;

/** What the page is held to, or all turns of its window. */
export type ShareBase = 'selection' | 'all turns';

interface RankingFile {
  noun: RankedNoun;
  rows: RankingRow[];
  whole: AdminUsageAggregate;
  accounts?: Record<string, AdminUsageAccount>;
  costs?: RankedCosts | null;
  /** What a share is of. */
  base?: ShareBase;
}

export function rankingCsv({
  noun,
  rows,
  whole,
  accounts,
  costs,
  base = 'selection',
}: RankingFile): string {
  const users = noun === 'user';
  const header: Cell[] = [
    users ? 'User' : 'Model',
    ...(users ? ['Account status'] : []),
    'Turns',
    'Tokens',
    'Input tokens',
    'Output tokens',
    `Share of ${base} (%)`,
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
  return `${[header, ...lines].map((line) => line.map(csvCell).join(',')).join('\r\n')}\r\n`;
}

export function rankingFileName(noun: RankedNoun, filters: AdminUsageFilters): string {
  const day = (value: string | undefined) => {
    const time = Date.parse(value ?? '');
    return Number.isFinite(time) ? new Date(time).toISOString().slice(0, 10) : 'window';
  };
  return `usage-${noun}s-${day(filters.since)}-to-${day(filters.until)}.csv`;
}
