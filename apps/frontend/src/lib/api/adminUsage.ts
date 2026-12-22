import type { AgentUsageStatus, AgentUsageTotalsApi } from './agents';
import { getJson, withQuery } from './request';

const USAGE = '/admin/agent/usage';

/** An unreported metric is null, never zero. */
type AdminUsageTotals = AgentUsageTotalsApi;

type AdminUsageUnknownRows = Record<Exclude<keyof AdminUsageTotals, 'calls'>, number>;

export interface AdminUsageAggregate {
  run_count: number;
  totals: AdminUsageTotals | null;
  unknown_rows: AdminUsageUnknownRows | null;
  oldest_queried_at: string | null;
  status_counts: Record<AgentUsageStatus, number>;
  active_runs: number;
}

export interface AdminUsageGroup {
  key: string | null;
  usage: AdminUsageAggregate;
}

export interface AdminUsageBreakdown {
  /** Groups before the first twenty were taken. */
  group_count: number;
  groups: AdminUsageGroup[];
  other: AdminUsageGroup | null;
}

export interface AdminUsageDay {
  date: string;
  since: string;
  until: string;
  usage: AdminUsageAggregate;
}

/** An account's own state and its application's. */
export interface AdminUsageAccount {
  status: 'active' | 'suspended' | 'deleted';
  admission: 'not_applied' | 'pending' | 'approved' | 'rejected' | 'revoked';
}

/**
 * From the model relay's records at listed prices, over whole UTC days, in micro-dollars. Not a
 * bill; turns on owners' own connections are not in it.
 */
export interface AdminUsageProvidedCost {
  first_day: string;
  last_day: string;
  cost_microusd: number;
  requests: number;
  estimated_requests: number;
  by_user: Record<string, number>;
  by_model: Record<string, number>;
  /** As many UTC days, ending the day before `first_day`. */
  previous: AdminUsagePreviousCost;
}

export interface AdminUsagePreviousCost {
  first_day: string;
  last_day: string;
  cost_microusd: number;
  requests: number;
}

export interface AdminUsage {
  summary: AdminUsageAggregate;
  days: AdminUsageDay[];
  by_user: AdminUsageBreakdown;
  by_model: AdminUsageBreakdown;
  /** An owner with no local account is absent. */
  accounts: Record<string, AdminUsageAccount>;
  /** Null while narrowed by agent or repository, which the relay does not record. */
  provided_cost: AdminUsageProvidedCost | null;
}

export interface AdminUsageFilters {
  since?: string;
  until?: string;
  user_id?: string;
  model?: string;
  runtime?: string;
  repo?: string;
}

export async function getAdminUsage(
  filters: AdminUsageFilters,
  signal?: AbortSignal,
): Promise<AdminUsage> {
  return getJson(withQuery(USAGE, { ...filters }), signal);
}
