import { describe, expect, it } from 'vitest';
import type { AgentJob } from '../types';
import { forkBlockedReason } from './forkAvailability';

/** A settled turn the server says can be forked. */
const FORKABLE = {
  state: 'done',
  sandboxId: 'asbx_1',
  workspaceShared: true,
  nativeForkAvailable: true,
} as AgentJob;

describe('why Fork cannot fork the shown turn', () => {
  it('has no reason when the server says the turn can be forked', () => {
    expect(forkBlockedReason(FORKABLE, false)).toBeNull();
  });

  it.each([
    ['a fork is being created', { ...FORKABLE }, true, 'fork.wait'],
    [
      'archived',
      { ...FORKABLE, archivedAt: '2026-09-10T00:00:00Z' },
      false,
      'fork.blocked.archived',
    ],
    ['running', { ...FORKABLE, state: 'running' as const }, false, 'fork.blocked.running'],
    ['no workspace', { ...FORKABLE, sandboxId: undefined }, false, 'fork.blocked.workspace'],
    [
      'the server’s reason',
      { ...FORKABLE, nativeForkAvailable: false, nativeForkUnavailable: 'host' as const },
      false,
      'fork.blocked.host',
    ],
    [
      'a fork being prepared, from a server that gives no reason',
      { ...FORKABLE, nativeForkAvailable: false, nativeState: 'fork_preparing' as const },
      false,
      'fork.blocked.forking',
    ],
    ['no reason given', { ...FORKABLE, nativeForkAvailable: false }, false, 'fork.blocked.unknown'],
  ])('says why: %s', (_case, job, forking, reason) => {
    expect(forkBlockedReason(job as AgentJob, forking)).toBe(reason);
  });

  it('puts what the page knows before the server’s reason', () => {
    const running = {
      ...FORKABLE,
      state: 'running' as const,
      nativeForkAvailable: false,
      nativeForkUnavailable: 'running' as const,
      archivedAt: '2026-09-10T00:00:00Z',
    };
    expect(forkBlockedReason(running as AgentJob, true)).toBe('fork.wait');
    expect(forkBlockedReason(running as AgentJob, false)).toBe('fork.blocked.archived');
  });
});
