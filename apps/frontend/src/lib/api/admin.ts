// Every endpoint here returns the whole pool, not the row it acted on: a claim landing during a
// drain changes other hosts too, so a page that patched one row would show a pool that never
// existed.

import { jsonRequest, requestJson, withQuery } from './request';

const HOSTS = '/admin/agent/runner-hosts';
const RUNTIME_VERSIONS = '/admin/agent/runtime-versions';
const HOST_SETTINGS = '/admin/agent/host-settings';

const hostPath = (host: string, suffix = '') => `${HOSTS}/${encodeURIComponent(host)}${suffix}`;

type AgentHostStatus = 'enrolling' | 'online' | 'draining' | 'disabled' | 'offline';

type CpuMissingReason = 'warming_up' | 'counter_reset' | 'source_unavailable' | 'invalid_sample';

type MemoryMissingReason = 'source_unavailable' | 'invalid_sample';

/**
 * `unverified`: nobody has proven that the measured disk is the one sandboxes write to.
 * `not_reported`: the runner never sent a storage figure.
 */
type StorageMissingReason =
  | 'not_reported'
  | 'disabled'
  | 'unsupported'
  | 'unverified'
  | 'source_unavailable'
  | 'invalid_sample';

export type CapacityInventoryStatus = 'available' | 'partial' | 'unavailable';

/** Counts containers, not conversations: a fork adds a member to an existing container. */
export interface AgentHostCapacityInventory {
  namespace: string | null;
  status: CapacityInventoryStatus;
  running: number | null;
  stopped: number | null;
  other_states: Record<string, number | null> | null;
  reason: string | null;
  duplicate_sandbox_id: boolean;
}

/** A null figure is not measured, never zero. */
export interface AgentHostCapacity {
  schema_version: number;
  source: string;
  sample_id: string;
  linux_boot_id: string | null;
  cpu_percent: number | null;
  cpu_logical_count: number | null;
  cpu_window_seconds: number | null;
  cpu_missing_reason: CpuMissingReason | null;
  memory_total_bytes: number | null;
  memory_available_bytes: number | null;
  memory_used_bytes: number | null;
  memory_used_percent: number | null;
  memory_missing_reason: MemoryMissingReason | null;
  /** The filesystem that holds the sandboxes' writable layers, as `df` reads it. */
  storage_total_bytes: number | null;
  /** Includes the blocks reserved for root, so used is never `total - available`. */
  storage_free_bytes: number | null;
  /** Excludes the reserved blocks. */
  storage_available_bytes: number | null;
  /** `total - free`: used plus available need not add up to the total. */
  storage_used_bytes: number | null;
  /** `100 × used / (used + available)`, as `df` prints it. */
  storage_used_percent: number | null;
  storage_source: string | null;
  storage_target: string | null;
  storage_missing_reason: StorageMissingReason | null;
  inventory: AgentHostCapacityInventory;
  received_at: string;
  sampled_at: string;
  sample_age_seconds: number;
  freshness: 'fresh' | 'stale';
}

export interface AgentRunnerHost {
  host: string;
  active: boolean;
  first_seen_at: string;
  last_seen_at: string;
  /** By the server's clock; its row's age while it has sent no heartbeat. */
  seconds_since_seen: number;
  status: AgentHostStatus;
  drain_fence_active?: boolean;
  removal_pending?: boolean;
  /** The Remove also moves this host's sandboxes to other hosts. */
  removal_moves_out?: boolean;
  /** Sandboxes this host can still move out while it is being removed. */
  sandboxes_left?: number | null;
  /** Sandboxes on it that can never move. */
  sandboxes_unmovable?: number | null;
  removal_leaves_unmoved?: boolean;
  /** False when the name is only a scheduling label, not an enrolled identity. */
  enrolled: boolean;
  labels: Record<string, unknown>;
  slots_total: number | null;
  slots_used: number;
  /**
   * The operator's limit, or null for the host's own; the scheduler admits against the lower of
   * this and `slots_total` until the host takes it up.
   */
  slots_desired: number | null;
  /** Why the host claims nothing despite having room; empty is healthy, null is not reported. */
  launch_error: string | null;
  runner_version: string | null;
  last_heartbeat_at: string | null;
  /** `''` is shared-kernel runc; null means that the host has never said. */
  sandbox_runtime: string | null;
  runtime_versions: Record<string, string> | null;
  /** Every CLI version in this host's image, by runtime, default first. */
  runtime_versions_available: Record<string, string[]> | null;
  /** Rotated by re-enrollment, so that a curve of the machine this one replaced is dropped. */
  capacity_epoch: string | null;
  /** Null when no observation has ever arrived, which is not an idle machine. */
  capacity: AgentHostCapacity | null;
  /** Values set for this server; they win over the global ones. */
  settings_desired: HostSettingValues;
  /** Null until the host has reported them. */
  settings_applied: HostSettingValues | null;
  /** The host's own `.env` or built-in values, used where no admin value is set. */
  settings_local: HostSettingValues | null;
  sandbox_archive_settings_applied_revision: number | null;
  /** Can be given untrusted (Kata) work but reports no container disk quota. */
  untrusted_without_disk_quota: boolean;
}

type HostSettingUnit = 'seconds' | 'MiB' | 'KiB' | 'count' | 'millicores';

export interface HostSettingDefinition {
  key: string;
  env: string;
  label: string;
  description: string;
  /** `page.md#section`. */
  guide?: string;
  unit: HostSettingUnit;
  default: number;
  minimum: number;
  maximum: number;
  scope: 'runner' | 'sandbox_manager' | 'both';
}

export type HostSettingValues = Record<string, number>;

export interface AgentRunnerHostPool {
  execution_profile: string;
  hosts: AgentRunnerHost[];
  active_host: string | null;
  /** A runtime absent here runs the claiming host's image default. */
  runtime_versions: Record<string, string>;
  host_settings: HostSettingValues;
  host_setting_definitions: HostSettingDefinition[];
  /** The server's clock when read; ages are measured from it, not from the browser's. */
  observed_at: string | null;
}

export type CapacityRange = '1h' | '6h' | '24h';

/** One minute of history; nulls mark a minute nobody observed, never zero. */
export interface AgentHostCapacityPoint {
  bucket_at: string;
  sampled_at: string | null;
  linux_boot_id: string | null;
  cpu_percent: number | null;
  cpu_logical_count: number | null;
  cpu_window_seconds: number | null;
  cpu_missing_reason: CpuMissingReason | null;
  memory_total_bytes: number | null;
  memory_available_bytes: number | null;
  memory_used_bytes: number | null;
  memory_used_percent: number | null;
  memory_missing_reason: MemoryMissingReason | null;
}

export interface AgentHostCapacityHistory {
  host: string;
  capacity_epoch: string | null;
  since: string;
  until: string;
  resolution_seconds: number;
  points: AgentHostCapacityPoint[];
}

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
 * Null clears a value, unnamed settings keep theirs, and hosts apply them from their next
 * heartbeat.
 */
export async function setAgentHostSettings(
  settings: Record<string, number | null>,
): Promise<AgentRunnerHostPool> {
  return requestJson(HOST_SETTINGS, jsonRequest('PUT', { settings }));
}

export async function setAgentRunnerHostSettings(
  host: string,
  settings: Record<string, number | null>,
): Promise<AgentRunnerHostPool> {
  return requestJson(hostPath(host, '/settings'), jsonRequest('PUT', { settings }));
}

/**
 * Fails with `no_move_target` or `cannot_move` when some sandboxes would stay, unless
 * `allowUnmoved`. `force` ends the attempts still running on the host: their work is requeued once,
 * and a chat whose turn may already have run is marked lost.
 */
export async function removeAgentRunnerHost(
  host: string,
  force = false,
  allowUnmoved = false,
): Promise<AgentRunnerHostPool> {
  const path = withQuery(hostPath(host, '/remove'), {
    force: force || undefined,
    allow_unmoved: allowUnmoved || undefined,
  });
  return requestJson(path, { method: 'POST' });
}

export type AdminAuditCategory =
  | 'accounts'
  | 'settings'
  | 'servers'
  | 'sandboxes'
  | 'measurements'
  | 'sensitive_access'
  | 'access_control'
  | 'admin_access';

/** `break_glass` belongs to no account: `ADMIN_TOKEN`, first-run setup or the bootstrap command. */
type AdminAuditActorType =
  | 'admin'
  | 'named_token'
  | 'break_glass'
  | 'service'
  | 'system'
  | 'user'
  | 'anonymous';

interface AdminAuditActorToken {
  id: string;
  name: string | null;
  owner_account_id: string | null;
}

/** `requested` runs later and reports a `result`. */
type AdminAuditOutcome = 'applied' | 'requested' | 'refused' | 'failed' | 'replayed';

export interface AdminAuditLogEntry {
  id: number;
  action: string;
  /** Null for an action this release does not know. */
  category: AdminAuditCategory | null;
  kind: 'change' | 'access' | 'self_service' | null;
  /** `admin:<account id>`, `token:<token id>`, `admin-token` or a worker's name. */
  actor_id: string | null;
  actor_type: AdminAuditActorType;
  actor_account_id: string | null;
  /** The name when the row was written; a named token's owner's. */
  actor_label: string | null;
  /** The account, or a named token's owner, was closed or erased since. */
  actor_deleted: boolean;
  actor_erased: boolean;
  actor_token?: AdminAuditActorToken | null;
  admin_ip: string;
  /** The account acted on, or the owner of what was. */
  target_user_id: string | null;
  subject_label: string | null;
  subject_deleted: boolean;
  subject_erased: boolean;
  target_type: string;
  target_id: string;
  target_label: string | null;
  details: Record<string, unknown> | null;
  success: boolean;
  outcome: AdminAuditOutcome;
  /** Null while a `requested` row still runs; `unrecorded` when what came of it was not kept. */
  result: 'applied' | 'failed' | 'cancelled' | 'unrecorded' | null;
  result_at: string | null;
  progress_at: string | null;
  reason: string | null;
  created_at: string;
}

export type AdminAuditActor = Pick<
  AdminAuditLogEntry,
  | 'actor_id'
  | 'actor_type'
  | 'actor_account_id'
  | 'actor_label'
  | 'actor_deleted'
  | 'actor_erased'
  | 'actor_token'
>;

export interface AdminAuditLogResponse {
  entries: AdminAuditLogEntry[];
  /** `before` of the next, older page. */
  next_before: number | null;
  /** Audit writes that failed in the last seven days; the actions themselves went ahead. */
  write_failures: { count: number; latest_at: string | null };
}

export interface AdminAuditLogQuery {
  category?: AdminAuditCategory | null;
  actors?: 'people' | 'all';
  user?: string | null;
  target?: { type: string; id: string } | null;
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
  { target, targetText, ...filters }: AdminAuditLogQuery = {},
  signal?: AbortSignal,
): Promise<AdminAuditLogResponse> {
  const path = withQuery('/admin/agent/audit-log', {
    category: filters.category,
    actors: filters.actors === 'all' ? 'all' : undefined,
    user: filters.user,
    target_type: target?.type,
    target_id: target?.id,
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
