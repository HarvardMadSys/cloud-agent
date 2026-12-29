import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import { describe, expect, it } from 'vitest';

import type { AdminSandbox, AdminSandboxDetail } from '@/lib/api/adminSandboxes';

import {
  isRecoverable,
  sandboxActionBlocked,
  sandboxActionState,
  type SandboxAction,
} from './sandboxActions';

const OBSERVED_AT = '2026-10-10T10:00:00.000Z';
const OBSERVED_MS = Date.parse(OBSERVED_AT);
/** The page's clock when it read the details; any value works. */
const READ_AT_MS = 5_000;

/** An ISO time `ms` before the server observed the sandbox. */
function before(ms: number): string {
  return new Date(OBSERVED_MS - ms).toISOString();
}

const LOAD = 'The sandbox has not been read yet.';
const REFRESH = 'This was read over 90 seconds ago. Check again before changing it.';
const ARCHIVING = 'Wait for the S3 archive and container deletion to finish.';
const DISCARDING = 'Wait for container deletion to finish. No S3 archive is being uploaded.';
const NOT_RUNNING = 'Only a running idle sandbox can be stopped.';
const TURNS = 'A turn is running. Wait for it to finish.';
const OPERATIONS = 'A workspace operation is running. Wait for it to finish.';
const TERMINALS_UNAVAILABLE = 'Terminal activity is unavailable. Check again to ask the server.';
const TERMINALS_STALE = 'Terminal activity is stale. Check again to ask the server.';
const TERMINALS_OPEN = 'Close all open terminals before stopping the sandbox.';
const NO_CURRENT_CONTAINER = 'The current container identity is unavailable.';
const NO_RETAINED_CONTAINER = 'The retained container identity is unavailable.';
const DELETED = 'This sandbox has already been deleted.';
const STOP_BEFORE_REMOVING =
  'Wait for the server to confirm a clean stop before removing this sandbox.';
const STOP_BEFORE_DELETING =
  'Wait for the server to confirm a clean stop before deleting this sandbox.';
const CHECKPOINT_ONLY = 'Only its checkpoint in S3 holds this sandbox';
const COLD_HOST_REPORTS = `${CHECKPOINT_ONLY}, and its server host-one still reports: the next message to one of its tasks restores it. It can be removed from the list once that server is offline.`;
const COLD_HOST_GONE = `${CHECKPOINT_ONLY}, so there is no container to archive. Use Delete without archive: no server holds it, so it is deleted at once.`;
const CAN_RESTORE =
  'Its tasks can still continue: their next message can restore this sandbox from its checkpoint. To delete the sandbox, first have its tasks deleted. Tasks of a closed account do not count, so for a suspended owner, close the account.';
const MESSAGE_WAITS =
  'A message of one of its tasks waits to run in this sandbox. To delete the sandbox, first have that message stopped or the task deleted. Tasks of a closed account do not count, so for a suspended owner, close the account.';
const NO_CONTAINER = 'This sandbox has no container to archive. Use Delete without archive.';
const COLD_WAIT = `${CHECKPOINT_ONLY}, so there is nothing to archive, and it can be deleted only once its server host-one is removed from the pool or has been silent for 30 minutes.`;
const COLD_WAIT_RESTORES = `${COLD_WAIT} Until then, the next message to one of its tasks restores it.`;
const COLD_WAIT_REMOVABLE = `${COLD_WAIT} Until then, remove it from the list to hide it.`;

type Flag =
  | 'forceDelete'
  | 'staleInventoryEntry'
  | 'deletionComplete'
  | 'deletionPending'
  | 'deletionRetryExhausted';

interface Case {
  name: string;
  /** Changes to a running, idle, current sandbox; null when no details are loaded. */
  sandbox: Partial<AdminSandbox> | null;
  detail?: Partial<Pick<AdminSandboxDetail, 'observed_at' | 'terminal_activity_error'>>;
  /** Milliseconds on the page's clock since the details were read. */
  elapsedMs?: number;
  stop: string | null;
  /** Archive and restore share one reason. */
  inventory: string | null;
  delete: string | null;
  discard: string | null;
  /** The reason that blocks every control; null unless the case names one. */
  controls?: string;
  /** The flags that are true; every other flag is false. */
  flags: Flag[];
}

function sandboxDetail(overrides: Partial<AdminSandbox>, detail: Case['detail']) {
  return {
    observed_at: OBSERVED_AT,
    members: [],
    deletion_attempts: [],
    latest_checkpoint: null,
    terminal_activity_error: null,
    ...detail,
    sandbox: {
      ...SANDBOX_DEFAULTS,
      id: 'sandbox-one',
      origin_thread_id: 'thread-one',
      title: 'Fix login',
      repo: 'org/repo',
      project_name: null,
      project_repositories: [],
      user_id: 'owner-one',
      host: 'host-one',
      host_status: 'online',
      host_last_heartbeat_at: OBSERVED_AT,
      state: 'running',
      container_id: 'container-one',
      container_name: 'sandbox-one',
      runtime_id: 'codex',
      runtime_version: '1',
      execution_profile: 'trusted-v1',
      memory_limit: '4g',
      cpu_limit: '2',
      member_count: 1,
      active_attempt_count: 0,
      active_operation_count: 0,
      terminal_count: 0,
      terminal_count_observed_at: OBSERVED_AT,
      created_at: OBSERVED_AT,
      last_activity_at: OBSERVED_AT,
      idle_deadline: null,
      updated_at: OBSERVED_AT,
      ...overrides,
    },
  } satisfies AdminSandboxDetail;
}

const NOT_STOPPED_STATES = ['starting', 'lost'] as const;

const CASES: Case[] = [
  // Every action needs current details.
  {
    name: 'no details are loaded',
    sandbox: null,
    stop: LOAD,
    inventory: LOAD,
    delete: LOAD,
    discard: LOAD,
    controls: LOAD,
    flags: [],
  },
  {
    name: 'details read 90 s ago are still current',
    sandbox: {},
    elapsedMs: 90_000,
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'details read over 90 s ago need a refresh',
    sandbox: {},
    elapsedMs: 90_001,
    stop: REFRESH,
    inventory: REFRESH,
    delete: REFRESH,
    discard: REFRESH,
    controls: REFRESH,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a needed refresh comes before a deletion in progress',
    sandbox: { deletion_state: 'pending' },
    elapsedMs: 90_001,
    stop: REFRESH,
    inventory: REFRESH,
    delete: REFRESH,
    discard: REFRESH,
    controls: REFRESH,
    flags: ['staleInventoryEntry', 'deletionPending'],
  },
  {
    name: 'a needed refresh blocks deleting a cold sandbox whose host is gone',
    sandbox: { state: 'cold', host_status: null },
    elapsedMs: 90_001,
    stop: REFRESH,
    inventory: REFRESH,
    delete: REFRESH,
    discard: REFRESH,
    controls: REFRESH,
    flags: ['staleInventoryEntry'],
  },

  {
    name: 'a delete without archive is in progress',
    sandbox: { deletion_state: 'pending', deletion_discard: true },
    stop: DISCARDING,
    inventory: DISCARDING,
    delete: DISCARDING,
    discard: DISCARDING,
    controls: DISCARDING,
    flags: ['deletionPending'],
  },
  {
    name: 'the archive is verified and the container deletion is in progress',
    sandbox: { deletion_state: 'archived' },
    stop: ARCHIVING,
    inventory: ARCHIVING,
    delete: ARCHIVING,
    discard: ARCHIVING,
    controls: ARCHIVING,
    flags: ['deletionPending'],
  },
  {
    name: 'a deletion in progress comes before the state and activity',
    sandbox: { deletion_state: 'archived', state: 'stopped', active_attempt_count: 1 },
    stop: ARCHIVING,
    inventory: ARCHIVING,
    delete: ARCHIVING,
    discard: ARCHIVING,
    controls: ARCHIVING,
    flags: ['deletionPending'],
  },
  {
    name: 'a delete without archive may take over an archive that is not stored yet',
    sandbox: { deletion_state: 'pending', state: 'stopped' },
    stop: ARCHIVING,
    inventory: ARCHIVING,
    delete: ARCHIVING,
    discard: null,
    controls: ARCHIVING,
    flags: ['deletionPending'],
  },
  {
    name: 'a needed refresh blocks taking over an archive that is not stored yet',
    sandbox: { deletion_state: 'pending', state: 'stopped' },
    elapsedMs: 90_001,
    stop: REFRESH,
    inventory: REFRESH,
    delete: REFRESH,
    discard: REFRESH,
    controls: REFRESH,
    flags: ['deletionPending'],
  },
  {
    name: 'a deletion in progress blocks deleting a cold sandbox whose host is gone',
    sandbox: { state: 'cold', host_status: null, deletion_state: 'pending' },
    stop: ARCHIVING,
    inventory: ARCHIVING,
    delete: ARCHIVING,
    discard: ARCHIVING,
    controls: ARCHIVING,
    flags: ['deletionPending'],
  },
  {
    name: 'a deletion out of retries blocks nothing',
    sandbox: { deletion_state: 'pending', deletion_retry_exhausted_at: OBSERVED_AT },
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete', 'deletionRetryExhausted'],
  },
  {
    name: 'a failed deletion blocks nothing',
    sandbox: { deletion_state: 'failed' },
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },

  // A deleted sandbox.
  {
    name: 'a deleted stopped sandbox can only leave inventory',
    sandbox: { deletion_state: 'deleted', state: 'stopped' },
    stop: NOT_RUNNING,
    inventory: null,
    delete: DELETED,
    discard: DELETED,
    flags: ['deletionComplete'],
  },
  {
    name: 'a deleted sandbox still recorded as running is never a stale entry',
    sandbox: { deletion_state: 'deleted', host_last_heartbeat_at: null },
    stop: null,
    inventory: null,
    delete: DELETED,
    discard: DELETED,
    flags: ['deletionComplete'],
  },
  {
    name: 'a deleted cold sandbox whose host is gone',
    sandbox: { deletion_state: 'deleted', state: 'cold', host_status: null },
    stop: NOT_RUNNING,
    inventory: null,
    delete: DELETED,
    discard: null,
    flags: ['deletionComplete'],
  },

  // Stop needs a running, idle sandbox with current terminal activity and a known container.
  {
    name: 'a running idle sandbox can be stopped, and deleted once the server verifies it',
    sandbox: {},
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  ...NOT_STOPPED_STATES.map(
    (state): Case => ({
      name: `a ${state} sandbox waits for a clean stop`,
      sandbox: { state },
      stop: NOT_RUNNING,
      inventory: STOP_BEFORE_REMOVING,
      delete: STOP_BEFORE_DELETING,
      discard: STOP_BEFORE_DELETING,
      flags: [],
    }),
  ),
  {
    name: 'active workspace operations',
    sandbox: { active_operation_count: 1 },
    stop: OPERATIONS,
    inventory: STOP_BEFORE_REMOVING,
    delete: OPERATIONS,
    discard: OPERATIONS,
    flags: [],
  },
  {
    name: 'active turns come before workspace operations',
    sandbox: { active_attempt_count: 1, active_operation_count: 1 },
    stop: TURNS,
    inventory: STOP_BEFORE_REMOVING,
    delete: TURNS,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'activity comes before a failed terminal check',
    sandbox: { active_attempt_count: 1 },
    detail: { terminal_activity_error: 'Terminal check failed.' },
    stop: TURNS,
    inventory: STOP_BEFORE_REMOVING,
    delete: TURNS,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'an empty terminal error ends the stop checks',
    sandbox: { terminal_count: null },
    detail: { terminal_activity_error: '' },
    stop: '',
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'a failed terminal check comes before missing terminal activity',
    sandbox: { terminal_count: null },
    detail: { terminal_activity_error: 'Terminal check failed.' },
    stop: 'Terminal check failed.',
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'no time for the terminal count',
    sandbox: { terminal_count_observed_at: null },
    stop: TERMINALS_UNAVAILABLE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'an unreadable time for the terminal count',
    sandbox: { terminal_count_observed_at: 'not a time' },
    stop: TERMINALS_UNAVAILABLE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'a terminal count 90 s old is current',
    sandbox: { terminal_count_observed_at: before(90_000) },
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'missing terminal activity comes before stale terminal activity',
    sandbox: { terminal_count: null, terminal_count_observed_at: before(90_001) },
    stop: TERMINALS_UNAVAILABLE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'time on the page since the details were read ages the terminal count',
    sandbox: { terminal_count_observed_at: before(50_000) },
    elapsedMs: 50_000,
    stop: TERMINALS_STALE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'a page clock that went back does not make the terminal count younger',
    sandbox: { terminal_count_observed_at: before(90_001) },
    elapsedMs: -10_000,
    stop: TERMINALS_STALE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'open terminals',
    sandbox: { terminal_count: 2 },
    stop: TERMINALS_OPEN,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'stale terminal activity comes before open terminals',
    sandbox: { terminal_count: 2, terminal_count_observed_at: before(90_001) },
    stop: TERMINALS_STALE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'no container identity',
    sandbox: { container_id: null },
    stop: NO_CURRENT_CONTAINER,
    inventory: STOP_BEFORE_REMOVING,
    delete: NO_RETAINED_CONTAINER,
    discard: NO_RETAINED_CONTAINER,
    flags: [],
  },
  {
    name: 'open terminals come before the missing container identity',
    sandbox: { terminal_count: 2, container_id: null },
    stop: TERMINALS_OPEN,
    inventory: STOP_BEFORE_REMOVING,
    delete: NO_RETAINED_CONTAINER,
    discard: NO_RETAINED_CONTAINER,
    flags: [],
  },
  {
    name: 'activity comes before the missing container identity in deleting',
    sandbox: { state: 'stopped', active_attempt_count: 1, container_id: null },
    stop: NOT_RUNNING,
    inventory: TURNS,
    delete: TURNS,
    discard: TURNS,
    flags: [],
  },

  // Inventory: a stopped or stale entry leaves it when idle; a removed one can always return.
  {
    name: 'a stopped sandbox with active workspace operations',
    sandbox: { state: 'stopped', active_operation_count: 1 },
    stop: NOT_RUNNING,
    inventory: OPERATIONS,
    delete: OPERATIONS,
    discard: OPERATIONS,
    flags: [],
  },
  {
    name: 'a removed sandbox can be restored whatever its state and activity',
    sandbox: { archived_at: OBSERVED_AT, active_attempt_count: 1 },
    stop: TURNS,
    inventory: null,
    delete: TURNS,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'a running sandbox whose host never reported is a stale entry',
    sandbox: { host_last_heartbeat_at: null },
    stop: null,
    inventory: null,
    delete: null,
    discard: null,
    flags: ['forceDelete', 'staleInventoryEntry'],
  },
  {
    name: 'a heartbeat 90 s old is current',
    sandbox: { host_last_heartbeat_at: before(90_000) },
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'a heartbeat over 90 s old makes a stale entry',
    sandbox: { host_last_heartbeat_at: before(90_001) },
    stop: null,
    inventory: null,
    delete: null,
    discard: null,
    flags: ['forceDelete', 'staleInventoryEntry'],
  },
  {
    name: 'an unreadable heartbeat does not make a stale entry',
    sandbox: { host_last_heartbeat_at: 'not a time' },
    stop: null,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'an unreadable server time does not make a stale entry',
    sandbox: { host_last_heartbeat_at: before(600_000) },
    detail: { observed_at: 'not a time' },
    stop: TERMINALS_STALE,
    inventory: STOP_BEFORE_REMOVING,
    delete: null,
    discard: null,
    flags: ['forceDelete'],
  },
  {
    name: 'activity keeps a stale entry in inventory',
    sandbox: { host_last_heartbeat_at: null, active_attempt_count: 1 },
    stop: TURNS,
    inventory: TURNS,
    delete: TURNS,
    discard: TURNS,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a stopped sandbox is never a stale entry',
    sandbox: { state: 'stopped', host_last_heartbeat_at: null },
    stop: NOT_RUNNING,
    inventory: null,
    delete: null,
    discard: null,
    flags: [],
  },

  {
    name: 'a cold sandbox whose host reported 90 s ago',
    sandbox: { state: 'cold', host_last_heartbeat_at: before(90_000) },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_WAIT_RESTORES,
    discard: COLD_WAIT_RESTORES,
    flags: [],
  },
  {
    name: 'a cold sandbox whose host has been silent over 90 s',
    sandbox: { state: 'cold', host_last_heartbeat_at: before(90_001) },
    stop: NOT_RUNNING,
    inventory: null,
    delete: COLD_WAIT_REMOVABLE,
    discard: COLD_WAIT_REMOVABLE,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a cold sandbox whose host has been silent exactly 30 minutes',
    sandbox: { state: 'cold', host_last_heartbeat_at: before(30 * 60_000) },
    stop: NOT_RUNNING,
    inventory: null,
    delete: COLD_WAIT_REMOVABLE,
    discard: COLD_WAIT_REMOVABLE,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a cold sandbox whose host has been silent over 30 minutes',
    sandbox: { state: 'cold', host_last_heartbeat_at: before(30 * 60_000 + 1) },
    stop: NOT_RUNNING,
    inventory: null,
    delete: COLD_HOST_GONE,
    discard: null,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a cold sandbox whose host never reported',
    sandbox: { state: 'cold', host_last_heartbeat_at: null },
    stop: NOT_RUNNING,
    inventory: null,
    delete: COLD_WAIT_REMOVABLE,
    discard: COLD_WAIT_REMOVABLE,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a cold sandbox whose host was removed from the pool',
    sandbox: { state: 'cold', host_status: 'disabled' },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_HOST_GONE,
    discard: null,
    flags: [],
  },
  {
    name: 'a cold sandbox whose host status was not sent',
    sandbox: { state: 'cold', host_status: undefined },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_WAIT_RESTORES,
    discard: COLD_WAIT_RESTORES,
    flags: [],
  },
  {
    name: 'an unreadable server time leaves only the host status to judge a cold sandbox',
    sandbox: { state: 'cold', host_last_heartbeat_at: before(60 * 60_000) },
    detail: { observed_at: 'not a time' },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_WAIT_RESTORES,
    discard: COLD_WAIT_RESTORES,
    flags: [],
  },
  {
    name: 'a gone host comes before activity in deleting a cold sandbox',
    sandbox: { state: 'cold', host_status: null, active_attempt_count: 1 },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_HOST_GONE,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'a cold sandbox whose last restore failed on a host that still reports',
    sandbox: { state: 'cold', container_id: null },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: NO_CONTAINER,
    discard: null,
    flags: [],
  },
  ...(['provisioning', 'starting', 'lost'] as const).map(
    (state): Case => ({
      name: `a ${state} sandbox that never had a container can be deleted without archive`,
      sandbox: { state, container_id: null },
      stop: NOT_RUNNING,
      inventory: STOP_BEFORE_REMOVING,
      delete: NO_CONTAINER,
      discard: null,
      flags: [],
    }),
  ),
  {
    name: 'a turn keeps a sandbox without a container from being deleted',
    sandbox: { state: 'provisioning', container_id: null, active_attempt_count: 1 },
    stop: NOT_RUNNING,
    inventory: STOP_BEFORE_REMOVING,
    delete: NO_CONTAINER,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'a sandbox whose first container is being created is busy',
    sandbox: { state: 'starting', container_id: null, active_attempt_count: 1 },
    stop: NOT_RUNNING,
    inventory: STOP_BEFORE_REMOVING,
    delete: NO_CONTAINER,
    discard: TURNS,
    flags: [],
  },
  {
    name: 'a failed restore that can be tried again keeps the sandbox',
    sandbox: { state: 'cold', container_id: null, restorable: true, awaited: 'restore' },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: CAN_RESTORE,
    discard: CAN_RESTORE,
    flags: [],
  },
  {
    name: 'a failed restore that can be tried again keeps the sandbox after its host is gone',
    sandbox: {
      state: 'cold',
      container_id: null,
      restorable: true,
      awaited: 'restore',
      host_status: 'disabled',
      host_last_heartbeat_at: null,
    },
    stop: NOT_RUNNING,
    inventory: null,
    delete: CAN_RESTORE,
    discard: CAN_RESTORE,
    flags: ['staleInventoryEntry'],
  },
  {
    name: 'a waiting message keeps a sandbox without a container',
    sandbox: { state: 'provisioning', container_id: null, awaited: 'turn' },
    stop: NOT_RUNNING,
    inventory: STOP_BEFORE_REMOVING,
    delete: MESSAGE_WAITS,
    discard: MESSAGE_WAITS,
    flags: [],
  },
  {
    name: 'a deleted sandbox that never had a container',
    sandbox: { state: 'lost', container_id: null, deletion_state: 'deleted' },
    stop: NOT_RUNNING,
    inventory: null,
    delete: DELETED,
    discard: DELETED,
    flags: ['deletionComplete'],
  },
  {
    name: 'a cold sandbox needs no container identity to be deleted without archive',
    sandbox: { state: 'cold', host_status: null, container_id: null },
    stop: NOT_RUNNING,
    inventory: COLD_HOST_REPORTS,
    delete: COLD_HOST_GONE,
    discard: null,
    flags: [],
  },
];

describe('sandboxActionState', () => {
  it.each(CASES)('$name', (row) => {
    const detail = row.sandbox && sandboxDetail(row.sandbox, row.detail);
    const state = sandboxActionState(detail, READ_AT_MS, READ_AT_MS + (row.elapsedMs ?? 0));
    expect(state).toStrictEqual({
      stopBlocked: row.stop,
      inventoryBlocked: row.inventory,
      deleteBlocked: row.delete,
      discardBlocked: row.discard,
      controlsBlocked: row.controls ?? null,
      forceDelete: row.flags.includes('forceDelete'),
      staleInventoryEntry: row.flags.includes('staleInventoryEntry'),
      deletionComplete: row.flags.includes('deletionComplete'),
      deletionPending: row.flags.includes('deletionPending'),
      deletionRetryExhausted: row.flags.includes('deletionRetryExhausted'),
    });
  });
});

describe('isRecoverable', () => {
  const lost: Partial<AdminSandbox> = { state: 'lost', container_id: null, restorable: true };
  it.each<[string, Partial<AdminSandbox>, boolean]>([
    ['a lost sandbox with its checkpoint', lost, true],
    ['one whose deletion failed', { ...lost, deletion_state: 'failed' }, true],
    ['one that is being deleted', { ...lost, deletion_state: 'pending' }, false],
    ['a deleted one', { ...lost, deletion_state: 'deleted' }, false],
    ['one without a checkpoint', { ...lost, restorable: false }, false],
    ['one that records a container', { ...lost, container_id: 'container-one' }, false],
    ['one that waits in its checkpoint', { ...lost, state: 'cold' }, false],
  ])('%s', (_name, sandbox, recoverable) => {
    expect(isRecoverable({ ...SANDBOX_DEFAULTS, ...sandbox } as AdminSandbox)).toBe(recoverable);
  });
});

describe('sandboxActionBlocked', () => {
  it('reads the reason of each action, with archive and restore sharing one', () => {
    const state = {
      stopBlocked: 'stop',
      inventoryBlocked: 'inventory',
      deleteBlocked: 'delete',
      discardBlocked: 'discard',
      controlsBlocked: null,
      forceDelete: false,
      staleInventoryEntry: false,
      deletionComplete: false,
      deletionPending: false,
      deletionRetryExhausted: false,
    };
    const reasons: Record<SandboxAction, string | null> = {
      stop: 'stop',
      archive: 'inventory',
      restore: 'inventory',
      delete: 'delete',
      discard: 'discard',
      recover: null,
    };
    for (const [kind, reason] of Object.entries(reasons)) {
      expect(sandboxActionBlocked(kind as SandboxAction, state)).toBe(reason);
    }
  });
});
