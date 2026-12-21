import type { AdminAuditLogEntry } from './admin';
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
