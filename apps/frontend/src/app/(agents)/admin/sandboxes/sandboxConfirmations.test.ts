import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import { describe, expect, it } from 'vitest';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { actionConfirmation, deletedRemains, taskCount } from './sandboxConfirmations';
import type { SandboxAction } from './sandboxActions';

const observedAt = '2026-10-10T10:00:00Z';

function sandbox(overrides: Partial<AdminSandbox> = {}): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id: 'sandbox-one',
    state: 'running',
    origin_thread_id: 'thread-one',
    title: 'Fix login',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    user_id: 'owner-one',
    host: 'host-one',
    container_id: 'container-one',
    container_name: 'sandbox-one',
    runtime_id: 'codex',
    runtime_version: '1',
    execution_profile: 'trusted-v1',
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 2,
    active_attempt_count: 0,
    created_at: observedAt,
    last_activity_at: observedAt,
    idle_deadline: null,
    updated_at: observedAt,
    host_last_heartbeat_at: observedAt,
    ...overrides,
  };
}

const NO_FLAGS = {
  deletionComplete: false,
  deletionRetryExhausted: false,
  staleInventoryEntry: false,
};

const RESUME =
  'Resume the existing deletion request for sandbox sandbox-one, shared by 2 tasks? It keeps its first choice to archive or not, and any archive already verified.';
const FORCE_DISCARD =
  'Permanently delete the sandbox shared by 2 tasks without uploading it to S3? The server first verifies that its container is stopped or dead, and idle; it does not stop a running one. Workspace files and agent session history on the server are destroyed and cannot be restored. Chat history remains.';
const STOPPED_DISCARD =
  'Permanently delete the stopped sandbox shared by 2 tasks without uploading it to S3? Workspace files and agent session history on the server are destroyed and cannot be restored. Chat history remains.';
const COLD_DISCARD =
  'Permanently delete sandbox sandbox-one, shared by 2 tasks? Only its checkpoint in S3 holds this sandbox, so it is deleted at once. The files saved in its checkpoint are lost to its tasks, and the tasks cannot continue. Their queued messages fail. Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.';
const FORCE_DELETE =
  'Archive to S3 and permanently delete the sandbox shared by 2 tasks? The server first verifies that its container is stopped or dead, and idle; it does not stop a running one. Workspace files and agent session history are uploaded to S3 and verified first. The agent’s sessions cannot be resumed. Chat history remains.';
const ARCHIVE_DELETE =
  'Archive to S3 and permanently delete the stopped sandbox shared by 2 tasks? Workspace files and agent session history are uploaded to S3 and verified first. The agent’s sessions cannot be resumed. Chat history remains.';
const REMOVE_DELETED =
  'Remove this deleted sandbox from the list? Its S3 archive and chat history stay.';
const REMOVE_DISCARDED = 'Remove this deleted sandbox from the list? Its chat history stays.';
const CONTAINERLESS_DISCARD =
  'Permanently delete sandbox sandbox-one, shared by 2 tasks? It has no container. If its server is still in the pool, it confirms that first. Its tasks cannot continue. Chat history remains.';
const RESTORABLE_DISCARD =
  'Permanently delete sandbox sandbox-one, shared by 2 tasks? It has no container. If its server is still in the pool, it confirms that first. The files saved in its checkpoint are lost to its tasks, and the tasks cannot continue. Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.';
const REMOVE_STALE =
  'Remove the entry of the sandbox shared by 2 tasks from the list? No container or file is deleted, and nothing is archived to S3. It returns when the server reports the sandbox running or new work resumes.';
const REMOVE_STOPPED =
  'Remove the stopped sandbox shared by 2 tasks from the list? Workspace files, agent sessions and chat history are kept. It returns when one of its tasks resumes.';

describe('taskCount', () => {
  it.each([
    [0, '0 tasks'],
    [1, '1 task'],
    [2, '2 tasks'],
  ])('%i', (count, text) => {
    expect(taskCount(count)).toBe(text);
  });
});

describe('deletedRemains', () => {
  it('names the S3 archive of a sandbox deleted with one', () => {
    expect(deletedRemains(sandbox())).toBe('Its S3 archive and chat history stay.');
  });

  it('names no archive for a sandbox deleted without one', () => {
    expect(deletedRemains(sandbox({ deletion_discard: true }))).toBe('Its chat history stays.');
  });
});

describe('actionConfirmation', () => {
  it.each([
    [2, 'Stop the idle sandbox shared by 2 tasks? '],
    [1, 'Stop the idle sandbox shared by 1 task? '],
  ])('stop, %i tasks', (members, scope) => {
    expect(actionConfirmation('stop', sandbox({ member_count: members }), NO_FLAGS)).toBe(
      `${scope}Its workspace files are kept. New work is blocked until the server confirms the stop.`,
    );
  });

  it('asks nothing before restoring a sandbox to inventory', () => {
    const flags = {
      deletionComplete: true,
      deletionRetryExhausted: true,
      staleInventoryEntry: true,
    };
    expect(actionConfirmation('restore', sandbox({ archived_at: observedAt }), flags)).toBeNull();
  });

  it.each<[string, SandboxAction, Partial<AdminSandbox>, boolean, string]>([
    ['resume before a running sandbox is verified', 'delete', {}, true, RESUME],
    ['resume of a discard', 'discard', { state: 'stopped' }, true, RESUME],
    [
      'discard that takes over a stopped archive',
      'discard',
      { state: 'stopped', deletion_state: 'pending' },
      true,
      STOPPED_DISCARD,
    ],
    ['discard of a running sandbox', 'discard', {}, false, FORCE_DISCARD],
    ['discard of a stopped sandbox', 'discard', { state: 'stopped' }, false, STOPPED_DISCARD],
    ['discard of a cold sandbox', 'discard', { state: 'cold' }, false, COLD_DISCARD],
    [
      'discard of a sandbox that never had a container',
      'discard',
      { state: 'lost', container_id: null },
      false,
      CONTAINERLESS_DISCARD,
    ],
    [
      'discard of a sandbox whose restores failed',
      'discard',
      { state: 'lost', container_id: null, restorable: true },
      false,
      RESTORABLE_DISCARD,
    ],
    ['force delete of a running sandbox', 'delete', {}, false, FORCE_DELETE],
    [
      'archive and delete of a stopped sandbox',
      'delete',
      { state: 'stopped' },
      false,
      ARCHIVE_DELETE,
    ],
  ])('%s', (_name, kind, overrides, deletionRetryExhausted, text) => {
    const flags = { ...NO_FLAGS, deletionRetryExhausted };
    expect(actionConfirmation(kind, sandbox(overrides), flags)).toBe(text);
  });

  it('counts one task in a deletion', () => {
    expect(actionConfirmation('delete', sandbox({ member_count: 1 }), NO_FLAGS)).toContain(
      'delete the sandbox shared by 1 task?',
    );
  });

  it.each<[string, Partial<AdminSandbox>, boolean, boolean, string]>([
    ['a deleted sandbox, archived', {}, true, false, REMOVE_DELETED],
    ['a deleted sandbox, discarded', { deletion_discard: true }, true, false, REMOVE_DISCARDED],
    ['a deleted sandbox before a stale entry', {}, true, true, REMOVE_DELETED],
    ['a stale entry', {}, false, true, REMOVE_STALE],
    ['a stopped sandbox', { state: 'stopped' }, false, false, REMOVE_STOPPED],
  ])('removal of %s', (_name, overrides, deletionComplete, staleInventoryEntry, text) => {
    const flags = { ...NO_FLAGS, deletionComplete, staleInventoryEntry };
    expect(actionConfirmation('archive', sandbox(overrides), flags)).toBe(text);
  });

  it('counts one task in a removal', () => {
    const stale = { ...NO_FLAGS, staleInventoryEntry: true };
    expect(actionConfirmation('archive', sandbox({ member_count: 1 }), stale)).toContain(
      'Remove the entry of the sandbox shared by 1 task from',
    );
    expect(actionConfirmation('archive', sandbox({ member_count: 1 }), NO_FLAGS)).toContain(
      'stopped sandbox shared by 1 task from',
    );
  });
});
