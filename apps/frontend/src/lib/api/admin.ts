// Every endpoint here returns the whole pool, not the row it acted on: a claim landing during a
// drain changes other hosts too, so a page that patched one row would show a pool that never
// existed.

import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson, withQuery } from './request';

const HOSTS = '/admin/agent/runner-hosts';
const RUNTIME_VERSIONS = '/admin/agent/runtime-versions';

const hostPath = (host: string, suffix = '') => `${HOSTS}/${encodeURIComponent(host)}${suffix}`;

/** Counts containers, not conversations: a fork adds a member to an existing container. */
export type AgentHostCapacityInventory = Required<ApiSchemas['HostCapacityInventory']>;

export type CapacityInventoryStatus = AgentHostCapacityInventory['status'];

/** Every field is sent; a null figure is not measured, never zero. */
export type AgentHostCapacity = Omit<Required<ApiSchemas['AgentHostCapacity']>, 'inventory'> & {
  inventory: AgentHostCapacityInventory;
};

/** Every field is sent, null where the host has not reported it. */
export type AgentRunnerHost = Omit<Required<ApiSchemas['AgentRunnerHost']>, 'capacity'> & {
  capacity: AgentHostCapacity | null;
};

export type HostSettingDefinition = ApiSchemas['HostSettingDefinition'];

export type HostSettingValues = Record<string, number>;

/** Every field is sent. */
export type AgentRunnerHostPool = Omit<
  Required<ApiSchemas['ListAgentRunnerHostsResponse']>,
  'hosts'
> & {
  hosts: AgentRunnerHost[];
};

export type CapacityRange = '1h' | '6h' | '24h';

/** One minute of history; nulls mark a minute nobody observed, never zero. */
export type AgentHostCapacityPoint = Required<ApiSchemas['AgentHostCapacityPoint']>;

/** Every field is sent. */
export type AgentHostCapacityHistory = Omit<
  Required<ApiSchemas['AgentHostCapacityHistoryResponse']>,
  'points'
> & {
  points: AgentHostCapacityPoint[];
};

export async function getAgentRunnerHosts(signal?: AbortSignal): Promise<AgentRunnerHostPool> {
  return requestJson(HOSTS, { signal });
}

export async function getAgentRunnerHostCapacityHistory(
  host: string,
  range: CapacityRange,
  signal?: AbortSignal,
): Promise<AgentHostCapacityHistory> {
  return requestJson(hostPath(host, `/capacity-history?range=${range}`), { signal });
}

export async function setActiveAgentRunnerHost(host: string | null): Promise<AgentRunnerHostPool> {
  return requestJson(`${HOSTS}/active`, jsonRequest('PUT', { host }));
}

/** Null goes back to the image default. A thread already running keeps its version. */
export async function setAgentRuntimeVersion(
  runtime: string,
  version: string | null,
): Promise<AgentRunnerHostPool> {
  return requestJson(RUNTIME_VERSIONS, jsonRequest('PUT', { runtime, version }));
}

/** A runner still polling there adds itself again within seconds. */
export async function forgetAgentRunnerHost(host: string): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host), { method: 'DELETE' });
}

/** The host takes no new turns; the ones it runs finish. */
export async function drainAgentRunnerHost(host: string): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host, '/drain'), { method: 'POST' });
}

/** Also cancels a pending removal. */
export async function undrainAgentRunnerHost(host: string): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host, '/undrain'), { method: 'POST' });
}

/** Mirror `HOST_CONCURRENCY_MIN_SLOTS` and `HOST_CONCURRENCY_MAX_SLOTS` on the server. */
export const MIN_HOST_SLOTS = 2;
export const MAX_HOST_SLOTS = 128;

/**
 * Saved is not applied: the host takes the number up from its next heartbeat. Running turns always
 * finish.
 */
export async function setAgentRunnerHostSlots(
  host: string,
  slots: number | null,
): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host, '/slots'), jsonRequest('PUT', { slots }));
}

/**
 * Null clears a value, unnamed settings keep theirs, and the host applies them from its next
 * heartbeat.
 */
export async function setAgentRunnerHostSettings(
  host: string,
  settings: Record<string, number | null>,
): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host, '/settings'), jsonRequest('PUT', { settings }));
}

/** Why a removal does not wait: the host is silent, is being removed, or a deployment holds it. */
export type ForceReason = 'gone' | 'now' | 'deployment';

/**
 * Fails with `no_move_target`, `checkpoints_off`, `settings_not_applied` or `cannot_move` when some
 * chats could not go on, unless `allowUnmoved`. `force` ends the attempts still running on the
 * host: their work is requeued once, and a chat whose turn may already have run is marked lost. It
 * is refused once its reason no longer holds.
 */
export async function removeAgentRunnerHost(
  host: string,
  force: ForceReason | false = false,
  allowUnmoved = false,
): Promise<AgentRunnerHostPool> {
  const path = withQuery(hostPath(host, '/remove'), {
    force: force ? true : undefined,
    reason: force || undefined,
    allow_unmoved: allowUnmoved || undefined,
  });
  return requestJson(path, { method: 'POST' });
}

/** Every field is sent, null where it does not apply; an earlier back end leaves out `changes`. */
export type AdminAuditLogEntry = Omit<
  Required<ApiSchemas['AdminAuditLogEntry']>,
  'actor_token' | 'changes'
> &
  Pick<ApiSchemas['AdminAuditLogEntry'], 'changes'> & {
    actor_token: Required<ApiSchemas['AuditActorToken']> | null;
  };

/** Null for an action this release does not know. */
export type AdminAuditCategory = NonNullable<AdminAuditLogEntry['category']>;

/** A compute connection's `added_by` sends no `actor_token`. */
export type AdminAuditActor = Pick<
  AdminAuditLogEntry,
  'actor_id' | 'actor_type' | 'actor_account_id' | 'actor_label' | 'actor_deleted' | 'actor_erased'
> &
  Partial<Pick<AdminAuditLogEntry, 'actor_token'>>;

/** Every field is sent. */
export type AdminAuditLogResponse = Omit<
  Required<ApiSchemas['AdminAuditLogResponse']>,
  'entries' | 'write_failures'
> & {
  entries: AdminAuditLogEntry[];
  write_failures: Required<ApiSchemas['AuditWriteFailures']>;
};

/** One setting, and the server or the lease whose own value it is, if any. */
export interface SettingPlace {
  document: string;
  key: string;
  /** With the document `server`. */
  host?: string;
  /** With the document `lease`. */
  allocation_id?: string;
}

export interface AdminAuditLogQuery {
  category?: AdminAuditCategory | null;
  /** `change` leaves out what was only looked at, and accounts changing themselves. */
  kind?: AdminAuditLogEntry['kind'];
  actors?: 'people' | 'all';
  user?: string | null;
  target?: { type: string; id: string } | null;
  /** The rows that recorded a change of it. */
  setting?: SettingPlace | null;
  action?: string | null;
  actor?: string | null;
  targetText?: string | null;
  q?: string | null;
  since?: string | null;
  until?: string | null;
  before?: number | null;
  limit?: number | null;
}

export async function listAdminAuditLog(
  { target, targetText, setting, ...filters }: AdminAuditLogQuery = {},
  signal?: AbortSignal,
): Promise<AdminAuditLogResponse> {
  const path = withQuery('/admin/agent/audit-log', {
    category: filters.category,
    kind: filters.kind,
    actors: filters.actors === 'all' ? 'all' : undefined,
    user: filters.user,
    target_type: target?.type,
    target_id: target?.id,
    document: setting?.document,
    setting: setting?.key,
    host: setting?.host,
    allocation_id: setting?.allocation_id,
    action: filters.action,
    actor: filters.actor,
    target: targetText,
    q: filters.q,
    since: filters.since,
    until: filters.until,
    before: filters.before,
    limit: filters.limit,
  });
  return requestJson(path, { signal });
}
