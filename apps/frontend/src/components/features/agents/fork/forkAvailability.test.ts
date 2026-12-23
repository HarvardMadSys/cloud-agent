import { describe, expect, it } from 'vitest';
import type { AgentJob } from '../types';
import { forkBlockedReason, messageForkBlocked, offersFork } from './forkAvailability';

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

  it('says why not', () => {
    for (const [_case, job, forking, reason] of [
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
      [
        'no reason given',
        { ...FORKABLE, nativeForkAvailable: false },
        false,
        'fork.blocked.unknown',
      ],
    ] as const) {
      expect.soft(forkBlockedReason(job as AgentJob, forking), _case).toBe(reason);
    }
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

describe('Fork from here and Edit & rewind on the messages', () => {
  it('are offered at a turn that can be forked, or could be once the workspace is free', () => {
    for (const [_case, anchor, offered] of [
      ['a turn that can be forked', { state: 'done', forkable: true }, true],
      [
        'a run in the workspace',
        { state: 'done', forkable: false, forkUnavailable: 'running' },
        true,
      ],
      [
        'a fork in the workspace',
        { state: 'done', forkable: false, forkUnavailable: 'forking' },
        true,
      ],
      // The server names a run first, so the turn's own outcome is checked here.
      [
        'a failed turn while a run goes',
        { state: 'failed', forkable: false, forkUnavailable: 'running' },
        false,
      ],
      [
        'an agent that cannot fork',
        { state: 'done', forkable: false, forkUnavailable: 'runtime' },
        false,
      ],
      [
        'a session not ready',
        { state: 'done', forkable: false, forkUnavailable: 'session' },
        false,
      ],
      ['no reason given', { state: 'done', forkable: false }, false],
    ] as const) {
      expect.soft(offersFork(anchor), _case).toBe(offered);
    }
  });

  it('cannot fork while the conversation is archived or busy', () => {
    for (const [_case, job, reason] of [
      ['nothing in the way', FORKABLE, null],
      ['archived', { ...FORKABLE, archivedAt: '2026-09-10T00:00:00Z' }, 'fork.blocked.archived'],
      ['running', { ...FORKABLE, state: 'running' as const }, 'fork.blocked.running'],
      [
        'a fork in the workspace',
        { ...FORKABLE, nativeForkAvailable: false, nativeForkUnavailable: 'forking' as const },
        'fork.blocked.forking',
      ],
      // A lasting reason belongs to one turn; it hides that turn's control instead.
      [
        'the shown turn’s own reason',
        { ...FORKABLE, nativeForkAvailable: false, nativeForkUnavailable: 'host' as const },
        null,
      ],
    ] as const) {
      expect.soft(messageForkBlocked(job as AgentJob), _case).toBe(reason);
    }
  });
});
