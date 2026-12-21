import { config } from '@/config/env';

import type { AgentUsageStatus, AgentUsageTotalsApi } from './agents';
import { fetchWithAuth, jsonOrThrow } from './client';

const USAGE = '/admin/agent/usage';

/** Known metric sums. An unreported metric stays null and is never a zero. */
type AdminUsageTotals = AgentUsageTotalsApi;

type AdminUsageUnknownRows = Record<Exclude<keyof AdminUsageTotals, 'calls'>, number>;

export interface AdminUsageAggregate {
  run_count: number;
  attempt_count: number;
  totals: AdminUsageTotals | null;
  unknown_rows: AdminUsageUnknownRows | null;
  estimated_calls: number;
  oldest_queried_at: string | null;
  runs_with_snapshot: number;
  missing_attempts: number;
  status_counts: Record<AgentUsageStatus, number>;
  active_runs: number;
  refreshing_runs: number;
}

export interface AdminUsageGroup {
  /** The complete stored identity; null is only an unknown configured model. */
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
  /** The intersection with the selection, not the interval of the usage. */
  since: string;
  until: string;
  usage: AdminUsageAggregate;
}

interface AdminUsageSelection {
  since: string;
  until: string;
  time_basis: 'job_created_at';
  day_timezone: 'UTC';
  model_basis: 'job_configured_model';
  user_id: string | null;
  model: string | null;
  runtime: string | null;
  repo: string | null;
}

/** An account's own state and its application's, the two People shows. */
export interface AdminUsageAccount {
  status: 'active' | 'suspended' | 'deleted';
  admission: 'not_applied' | 'pending' | 'approved' | 'rejected' | 'revoked';
}

/**
 * What the deployment's provided models cost, as the model relay recorded it:
 * each request's tokens at the model's listed prices then, over whole UTC days
 * from `first_day` to `last_day`. Arithmetic on listed prices, not a bill, and
 * not from the agents' reports. A turn on an owner's own connection is billed
 * by that owner's provider and is not in it. Money is in micro-dollars.
 */
export interface AdminUsageProvidedCost {
  first_day: string;
  last_day: string;
  cost_microusd: number;
  requests: number;
  /** Of `requests`: recorded by estimate, the provider's answer naming no usage. */
  estimated_requests: number;
  /** Each ranked account the relay recorded requests for. */
  by_user: Record<string, number>;
  /** Each ranked model the relay recorded requests for. */
  by_model: Record<string, number>;
  /**
   * The same filters over as many UTC days, ending the day before `first_day`,
   * for the change beside the cost. The window before this one would share
   * the day this one starts in.
   */
  previous: AdminUsagePreviousCost;
}

/** The provided models' cost over the whole UTC days `first_day` to `last_day`. */
export interface AdminUsagePreviousCost {
  first_day: string;
  last_day: string;
  cost_microusd: number;
  requests: number;
}

export interface AdminUsage {
  schema_version: 2;
  /** Every number is what agents reported about their own model calls. */
  source: 'runtime_reported';
  finalized: false;
  selection: AdminUsageSelection;
  generated_at: string;
  summary: AdminUsageAggregate;
  days: AdminUsageDay[];
  by_user: AdminUsageBreakdown;
  by_model: AdminUsageBreakdown;
  /** Each account `by_user` ranks; an owner with no local account is absent. */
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
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== '') params.set(key, value);
  }
  const query = params.size ? `?${params}` : '';
  return jsonOrThrow<AdminUsage>(
    await fetchWithAuth(config.apiBase, `${USAGE}${query}`, { signal, cache: 'no-store' }),
  );
}
