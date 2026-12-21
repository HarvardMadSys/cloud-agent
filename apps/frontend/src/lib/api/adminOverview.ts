import type { AdminAuditLogEntry } from './admin';
import type { AdminUsageAggregate, AdminUsageBreakdown } from './adminUsage';
import { getJson } from './request';

/** What the admin Overview reads in one request; its other cards read their own pages' routes. */
export interface AdminOverview {
  generated_at: string;
  /** Applications waiting for review, as the Users page's Waiting view counts them. */
  pending_applications: { count: number; oldest_submitted_at: string | null };
  /** Turns created in the window that have failed so far. */
  failed_turns: { count: number; since: string; until: string };
  /** The latest sensitive actions people took, newest first, as the Audit log reads them. */
  sensitive_events: AdminAuditLogEntry[];
}

export function getAdminOverview(signal?: AbortSignal): Promise<AdminOverview> {
  return getJson('/admin/agent/overview', signal);
}

/**
 * The accounts with the most reported tokens over the last 7 days, as the
 * Usage page counts and ranks them. The window ends when the server read it.
 */
export interface AdminOverviewTopUsers {
  since: string;
  until: string;
  generated_at: string;
  /** Every turn created in the window, as the Usage page's summary counts it. */
  summary: AdminUsageAggregate;
  /** The first accounts of the Usage page's ranking by user. */
  by_user: AdminUsageBreakdown;
}

export function getAdminOverviewTopUsers(signal?: AbortSignal): Promise<AdminOverviewTopUsers> {
  return getJson('/admin/agent/overview/top-users', signal);
}
