import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';
import type { Sent } from './sent';

const USAGE = '/admin/agent/usage';

export type AdminUsageAggregate = Sent<ApiSchemas['AdminUsageAggregate']>;

export type AdminUsageGroup = Sent<ApiSchemas['AdminUsageGroup']>;

export type AdminUsageBreakdown = Sent<ApiSchemas['AdminUsageBreakdown']>;

export type AdminUsageDay = Sent<ApiSchemas['AdminUsageDay']>;

/** An account's own state and its application's. */
export type AdminUsageAccount = Sent<ApiSchemas['AdminUsageAccount']>;

/**
 * From the model relay's records at listed prices, over whole UTC days, in micro-dollars. Not a
 * bill; turns on owners' own connections are not in it.
 */
export type AdminUsageProvidedCost = Sent<ApiSchemas['AdminUsageProvidedCost']>;

/** Of one whole UTC day; today's so far. */
export type AdminUsageDayCost = Sent<ApiSchemas['AdminUsageDayCost']>;

export type AdminUsagePreviousCost = Sent<ApiSchemas['AdminUsagePreviousCost']>;

export type AdminUsage = Sent<ApiSchemas['AdminUsageResponse']>;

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
