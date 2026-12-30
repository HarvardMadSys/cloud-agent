import type { AdminAuditLogEntry } from './admin';
import type { ApiSchemas } from './generated';
import { getJson } from './request';

type Sent = ApiSchemas['AdminOverview'];
type Applications = ApiSchemas['OverviewPendingApplications'];
type FailedTurns = ApiSchemas['OverviewFailedTurns'];

/**
 * What the Overview reads. The fields that may be absent are those that the release before did not
 * send: it can still answer while the service is updated.
 */
export type AdminOverview = Pick<Sent, 'generated_at'> &
  Partial<Pick<Sent, 'turns' | 'unfinished_deletions'>> & {
    /** The newest changes that matter most, newest first. */
    sensitive_events: AdminAuditLogEntry[];
    pending_applications: Pick<Applications, 'count' | 'oldest_submitted_at'> &
      Partial<Pick<Applications, 'names'>>;
    failed_turns: Omit<FailedTurns, 'most_on'> & Partial<Pick<FailedTurns, 'most_on'>>;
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
