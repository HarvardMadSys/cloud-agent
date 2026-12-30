import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { AdminOverview, AdminSecurityChecks, SecurityCheck } from '@/lib/api/adminOverview';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import { allocationFields, nodeAddress, operationFields, renewalPolicy } from './compute';

/** When the Overview's fixtures were read. */
export const OVERVIEW_NOW = Date.UTC(2026, 11, 21, 12);
const DAY = 86_400_000;
const iso = (time: number) => new Date(time).toISOString();

/** An overview with nothing to say. */
export function quietOverview(over: Partial<AdminOverview> = {}): AdminOverview {
  return {
    generated_at: iso(OVERVIEW_NOW),
    pending_applications: { count: 0, oldest_submitted_at: null, names: [] },
    turns: { running: 0, waiting: 0 },
    failed_turns: {
      count: 0,
      since: iso(OVERVIEW_NOW - DAY),
      until: iso(OVERVIEW_NOW),
      most_on: null,
    },
    unfinished_deletions: { count: 0, oldest: [] },
    sensitive_events: [],
    ...over,
  };
}

/** Every check passed, but those in `over`, which stand in the place of the check they name. */
export function securityChecks(...over: SecurityCheck[]): AdminSecurityChecks {
  const passed: SecurityCheck[] = [
    {
      id: 'signup',
      status: 'passed',
      signup_open: false,
      approval: 'manual',
      signup_domains: 0,
      provider_approves: false,
    },
    { id: 'captcha', status: 'passed', signup_open: false, configured: true, site_key_set: true },
    { id: 'alert_webhook', status: 'passed', setting: 'alert_webhook_url', configured: true },
    { id: 'status_page', status: 'passed', setting: 'site.status_url', configured: true },
    {
      id: 'admin_token_use',
      status: 'passed',
      token_set: false,
      actions: 0,
      latest_at: null,
      since: iso(OVERVIEW_NOW - 7 * DAY),
    },
    { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
  ];
  return {
    generated_at: iso(OVERVIEW_NOW),
    checks: passed.map((check) => over.find(({ id }) => id === check.id) ?? check),
  };
}

/** A server that is ready, with one node that runs the host `<id>-host`. */
export function allocation(id: string, over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
    ...allocationFields,
    id,
    name: id,
    provider_id: 'cloudlab',
    state: 'ready',
    external_id: `experiment-${id}`,
    expires_at: null,
    expiration_known: Boolean(over.expires_at),
    observed_at: iso(OVERVIEW_NOW),
    created_at: iso(OVERVIEW_NOW - 2 * DAY),
    revision: 1,
    allowed_actions: [],
    blocked_reasons: [],
    nodes: [{ ...nodeAddress, id: `${id}-node`, name: `${id}-node`, hosts: [`${id}-host`] }],
    policy: renewalPolicy(),
    ...over,
  };
}

export function serverOperation(
  server: string,
  kind: string,
  over: Partial<ComputeOperation> = {},
): ComputeOperation {
  return {
    ...operationFields,
    id: `${server}-${kind}`,
    request_id: `request-${server}-${kind}`,
    allocation_id: server,
    kind,
    state: 'succeeded',
    step: 'done',
    message: '',
    allowed_actions: [],
    blocked_reasons: [],
    created_at: iso(OVERVIEW_NOW - DAY),
    updated_at: iso(OVERVIEW_NOW - DAY),
    ...over,
  };
}

/** An administrator's suspension of an account, unless `over` says otherwise. */
export function auditEntry(id: number, over: Partial<AdminAuditLogEntry> = {}): AdminAuditLogEntry {
  return {
    id,
    action: 'agent.local_account.suspend',
    category: 'accounts',
    kind: 'change',
    actor_id: 'admin:u-ada',
    actor_type: 'admin',
    actor_account_id: 'u-ada',
    actor_label: 'Ada',
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: 'acct-probe-1',
    subject_label: 'probe@example.com',
    subject_deleted: false,
    subject_erased: false,
    target_type: 'account',
    target_id: 'acct-probe-1',
    target_label: null,
    details: null,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: iso(OVERVIEW_NOW - 7_200_000),
    ...over,
  };
}
