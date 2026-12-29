import type { AdminAuditLogEntry } from './admin';
import type { AdminUsageAggregate, AdminUsageBreakdown } from './adminUsage';
import type { ApiSchemas } from './generated';
import { getJson } from './request';

/** What the page shows of it, all of which is sent. Sensitive events are the Audit log's entries. */
export type AdminOverview = Pick<ApiSchemas['AdminOverview'], 'generated_at'> & {
  pending_applications: Omit<Required<ApiSchemas['OverviewPendingApplications']>, 'names'>;
  failed_turns: Omit<ApiSchemas['OverviewFailedTurns'], 'most_on'>;
  sensitive_events: AdminAuditLogEntry[];
};

export function getAdminOverview(signal?: AbortSignal): Promise<AdminOverview> {
  return getJson('/admin/agent/overview', signal);
}

/** The figures keep the Usage page's own types. */
export type AdminOverviewTopUsers = Omit<ApiSchemas['OverviewTopUsers'], 'summary' | 'by_user'> & {
  summary: AdminUsageAggregate;
  by_user: AdminUsageBreakdown;
};

export function getAdminOverviewTopUsers(signal?: AbortSignal): Promise<AdminOverviewTopUsers> {
  return getJson('/admin/agent/overview/top-users', signal);
}

export type AdminSecurityChecks = ApiSchemas['AdminSecurityChecks'];

export type SecurityCheck = AdminSecurityChecks['checks'][number];

/** `warning` may be intended; `failed` is a risk to fix. */
export type SecurityCheckStatus = SecurityCheck['status'];

export function getSecurityChecks(signal?: AbortSignal): Promise<AdminSecurityChecks> {
  return getJson('/admin/agent/overview/security-checks', signal);
}
