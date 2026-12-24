import type { AdminAuditLogEntry } from './admin';
import type { AdminUsageAggregate, AdminUsageBreakdown } from './adminUsage';
import type { ApiSchemas } from './generated';
import { getJson } from './request';

/** Every field is sent; its sensitive events are the Audit log's entries. */
export type AdminOverview = Omit<
  Required<ApiSchemas['AdminOverview']>,
  'pending_applications' | 'sensitive_events'
> & {
  pending_applications: Required<ApiSchemas['OverviewPendingApplications']>;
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
