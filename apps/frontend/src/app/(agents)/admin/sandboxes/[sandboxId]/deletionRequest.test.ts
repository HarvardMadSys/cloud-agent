import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import { describe, expect, it } from 'vitest';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { deletionConfirmation, deletionControls } from './deletionRequest';

const OBSERVED_AT = '2026-10-10T10:00:00.000Z';
const SERVER_NOW = Date.parse(OBSERVED_AT);

/** A stopped, idle sandbox with its retained container, nothing being deleted. */
function sandbox(overrides: Partial<AdminSandbox> = {}): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id: 'sandbox-one',
    origin_thread_id: 'thread-one',
    title: null,
    repo: null,
    user_id: 'owner-one',
    host: 'host-one',
    container_id: 'container-one',
    container_name: 'agent-sandbox-one',
    runtime_id: 'codex',
    runtime_version: null,
    execution_profile: 'trusted-v1',
    state: 'stopped',
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 1,
    active_attempt_count: 0,
    created_at: '2026-10-10T09:00:00Z',
    last_activity_at: '2026-10-10T09:00:00Z',
    idle_deadline: null,
    updated_at: OBSERVED_AT,
    host_last_heartbeat_at: OBSERVED_AT,
    host_status: 'online',
    ...overrides,
  };
}

const VERIFY =
  'Verify the exact retained container shared by 2 sessions is stopped or dead, and idle. The server refuses if that exact container is still running or has activity; this action does not stop a running container. ';
const ARCHIVE =
  'Archive to S3 and permanently delete sandbox sandbox-one, shared by 2 sessions? Workspace files and native session history will be uploaded to S3 and verified before the retained container is deleted. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.';
const DISCARD =
  'Permanently delete sandbox sandbox-one, shared by 2 sessions, without uploading it to S3? Workspace files and native session history on the host will be destroyed and cannot be restored. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.';
const DISCARD_COLD =
  'Permanently delete sandbox sandbox-one, shared by 2 sessions? Only its checkpoint in S3 holds this sandbox and its host is gone, so it is deleted at once and no host is asked. Its chats’ queued messages fail, and live native resume will no longer be available. Chat history remains. The checkpoint stays in S3 under the bucket’s lifecycle rules.';

describe('deletionConfirmation', () => {
  const plain = { discard: false, force: false, resume: false };

  it.each([
    { name: 'archive and delete', options: plain, text: ARCHIVE },
    {
      name: 'verify stopped, then archive',
      options: { ...plain, force: true },
      text: VERIFY + ARCHIVE,
    },
    { name: 'delete without archive', options: { ...plain, discard: true }, text: DISCARD },
    {
      name: 'verify stopped, then delete without archive',
      options: { discard: true, force: true, resume: false },
      text: VERIFY + DISCARD,
    },
  ])('$name', ({ options, text }) => {
    expect(deletionConfirmation(sandbox(), 2, options)).toBe(text);
  });

  it('asks about a cold sandbox the way the shared discard confirmation does', () => {
    expect(deletionConfirmation(sandbox({ state: 'cold' }), 2, { ...plain, discard: true })).toBe(
      DISCARD_COLD,
    );
    expect(deletionConfirmation(sandbox({ state: 'cold' }), 2, plain)).toBe(ARCHIVE);
  });

  it('asks to resume a request out of retries, whatever else is chosen', () => {
    const resume =
      'Resume the existing deletion request for sandbox sandbox-one, shared by 2 sessions? Its original archive/discard choice and any verified archive receipt will be retained.';
    expect(deletionConfirmation(sandbox(), 2, { ...plain, resume: true })).toBe(resume);
    expect(deletionConfirmation(sandbox(), 2, { discard: true, force: true, resume: true })).toBe(
      resume,
    );
  });

  it('names what is lost when a delete without archive takes over a stopped archive', () => {
    const stopped = sandbox({ deletion_state: 'pending' });
    const options = { ...plain, discard: true, resume: true };
    expect(deletionConfirmation(stopped, 2, options)).toBe(DISCARD);
    expect(deletionConfirmation({ ...stopped, deletion_discard: true }, 2, options)).toMatch(
      /^Resume the existing deletion request/,
    );
  });

  it('counts one session in the singular and any other number in the plural', () => {
    expect(deletionConfirmation(sandbox(), 1, plain)).toContain(', shared by 1 session?');
    expect(deletionConfirmation(sandbox(), 0, plain)).toContain(', shared by 0 sessions?');
  });
});

const LOAD = 'Load the current sandbox before deleting it.';
const ARCHIVING = 'Wait for the S3 archive and container deletion to finish.';
const DISCARDING = 'Wait for container deletion to finish. No S3 archive is being uploaded.';
const DELETED = 'This sandbox has already been deleted.';
const TURNS = 'Wait for all active turns to finish.';
const OPERATIONS = 'Wait for active workspace operations to finish.';
const NO_CONTAINER = 'The retained container identity is unavailable.';
const NOT_STOPPED = 'Wait for the host to confirm a clean stop before deleting this sandbox.';
const CHECKPOINT_ONLY = 'Only its checkpoint in S3 holds this sandbox';
const COLD_HOST_GONE = `${CHECKPOINT_ONLY}, so there is no container to archive. Use Delete without archive: no host holds it, so it is deleted at once.`;
const COLD_WAIT = `${CHECKPOINT_ONLY}, so there is nothing to archive, and it can be deleted only once its host host-one is removed from the pool or has been silent for 30 minutes. Until then, the next message to one of its chats restores it.`;

describe('deletionControls', () => {
  it.each<{
    name: string;
    sandbox: AdminSandbox | undefined;
    pending?: boolean;
    complete?: boolean;
    forceDelete: boolean;
    deleteBlocked: string | null;
    discardBlocked: string | null;
  }>([
    {
      name: 'nothing loaded',
      sandbox: undefined,
      forceDelete: false,
      deleteBlocked: LOAD,
      discardBlocked: LOAD,
    },
    {
      name: 'a stopped, idle sandbox',
      sandbox: sandbox(),
      forceDelete: false,
      deleteBlocked: null,
      discardBlocked: null,
    },
    {
      name: 'a running, idle sandbox',
      sandbox: sandbox({ state: 'running' }),
      forceDelete: true,
      deleteBlocked: null,
      discardBlocked: null,
    },
    {
      name: 'a running sandbox with active turns, which still offers the stopped check',
      sandbox: sandbox({ state: 'running', active_attempt_count: 1 }),
      forceDelete: true,
      deleteBlocked: TURNS,
      discardBlocked: TURNS,
    },
    {
      name: 'a running sandbox without its container',
      sandbox: sandbox({ state: 'running', container_id: null }),
      forceDelete: false,
      deleteBlocked: NO_CONTAINER,
      discardBlocked: NO_CONTAINER,
    },
    {
      name: 'a running sandbox whose archive is stored, busy before active work',
      sandbox: sandbox({ state: 'running', deletion_state: 'archived', active_operation_count: 1 }),
      pending: true,
      forceDelete: false,
      deleteBlocked: ARCHIVING,
      discardBlocked: ARCHIVING,
    },
    {
      name: 'an archive that is not stored yet, which a delete without archive may take over',
      sandbox: sandbox({ deletion_state: 'pending' }),
      pending: true,
      forceDelete: false,
      deleteBlocked: ARCHIVING,
      discardBlocked: null,
    },
    {
      name: 'a deletion without archive in progress',
      sandbox: sandbox({ deletion_state: 'archived', deletion_discard: true }),
      pending: true,
      forceDelete: false,
      deleteBlocked: DISCARDING,
      discardBlocked: DISCARDING,
    },
    {
      name: 'a deleted sandbox recorded as running',
      sandbox: sandbox({ state: 'running', deletion_state: 'deleted' }),
      complete: true,
      forceDelete: false,
      deleteBlocked: DELETED,
      discardBlocked: DELETED,
    },
    {
      name: 'a sandbox that has not stopped',
      sandbox: sandbox({ state: 'stopping' }),
      forceDelete: false,
      deleteBlocked: NOT_STOPPED,
      discardBlocked: NOT_STOPPED,
    },
    {
      name: 'a cold sandbox whose host still reports',
      sandbox: sandbox({ state: 'cold' }),
      forceDelete: false,
      deleteBlocked: COLD_WAIT,
      discardBlocked: COLD_WAIT,
    },
    {
      name: 'a cold sandbox whose host is gone',
      sandbox: sandbox({ state: 'cold', host_status: null }),
      forceDelete: false,
      deleteBlocked: COLD_HOST_GONE,
      discardBlocked: null,
    },
    {
      name: 'a cold sandbox whose host is gone, with a workspace operation',
      sandbox: sandbox({ state: 'cold', host_status: null, active_operation_count: 1 }),
      forceDelete: false,
      deleteBlocked: COLD_HOST_GONE,
      discardBlocked: OPERATIONS,
    },
    {
      name: 'a cold sandbox whose host is gone, with a deletion in progress, which discard ignores',
      sandbox: sandbox({ state: 'cold', host_status: null, deletion_state: 'pending' }),
      pending: true,
      forceDelete: false,
      deleteBlocked: ARCHIVING,
      discardBlocked: null,
    },
  ])('$name', ({ name: _name, sandbox: value, pending = false, complete = false, ...expected }) => {
    expect(deletionControls(value, SERVER_NOW, pending, complete)).toStrictEqual(expected);
  });
});
