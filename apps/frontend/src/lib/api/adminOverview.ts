import type { AdminAuditLogEntry } from './admin';
import type { ApiSchemas } from './generated';
import { getJson } from './request';

/** What the Overview reads. */
export type AdminOverview = Omit<ApiSchemas['AdminOverview'], 'sensitive_events'> & {
  /** The newest changes that matter most, newest first. */
  sensitive_events: AdminAuditLogEntry[];
};

export function getAdminOverview(signal?: AbortSignal): Promise<AdminOverview> {
  return getJson('/admin/agent/overview', signal);
}

export type AdminSecurityChecks = ApiSchemas['AdminSecurityChecks'];

export type SecurityCheck = AdminSecurityChecks['checks'][number];

/** `warning` may be intended; `failed` is a risk to fix. */
export type SecurityCheckStatus = SecurityCheck['status'];

export function getSecurityChecks(signal?: AbortSignal): Promise<AdminSecurityChecks> {
  return getJson('/admin/agent/overview/security-checks', signal);
}
