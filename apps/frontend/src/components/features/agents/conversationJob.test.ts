import { describe, expect, it } from 'vitest';

import type { AgentJobApiState } from '@/lib/api/agents';
import {
  isActiveConversationState,
  isActiveJobState,
  isSuccessfulState,
  lostContextCause,
  sandboxAsleep,
} from './conversationJob';
import type { AgentJobState, ConversationState } from './types';

// The compiler rejects a table that misses a state or names an unknown one.
const SHOWN_TURN_ACTIVE: Record<AgentJobState, boolean> = {
  queued: true,
  running: true,
  needs_review: false,
  done: false,
  failed: false,
  cancelled: false,
};
const API_TURN_ACTIVE: Record<AgentJobApiState, boolean> = {
  queued: true,
  running: true,
  succeeded: false,
  failed: false,
  cancelled: false,
};
const CONVERSATION_ACTIVE: Record<ConversationState, boolean> = {
  queued: true,
  running: true,
  idle: false,
  failed: false,
};
const SHOWN_TURN_SUCCESSFUL: Record<AgentJobState, boolean> = {
  queued: false,
  running: false,
  needs_review: true,
  done: true,
  failed: false,
  cancelled: false,
};

function readEach<State extends string>(
  states: Record<State, boolean>,
  read: (state: State) => boolean,
) {
  const names = Object.keys(states) as State[];
  return Object.fromEntries(names.map((state) => [state, read(state)]));
}

describe('isActiveJobState', () => {
  it('reads each state of a shown turn', () => {
    expect(readEach(SHOWN_TURN_ACTIVE, isActiveJobState)).toEqual(SHOWN_TURN_ACTIVE);
  });

  it('reads each state of an API turn', () => {
    expect(readEach(API_TURN_ACTIVE, isActiveJobState)).toEqual(API_TURN_ACTIVE);
  });

  it('reads a missing state as settled', () => {
    expect(isActiveJobState(undefined)).toBe(false);
    expect(isActiveJobState(null)).toBe(false);
  });
});

describe('isActiveConversationState', () => {
  it('reads each state of a conversation', () => {
    expect(readEach(CONVERSATION_ACTIVE, isActiveConversationState)).toEqual(CONVERSATION_ACTIVE);
  });

  it('reads a missing state as settled', () => {
    expect(isActiveConversationState(undefined)).toBe(false);
    expect(isActiveConversationState(null)).toBe(false);
  });
});

describe('isSuccessfulState', () => {
  it('reads each state of a turn', () => {
    expect(readEach(SHOWN_TURN_SUCCESSFUL, isSuccessfulState)).toEqual(SHOWN_TURN_SUCCESSFUL);
  });

  it('reads a missing state as not successful', () => {
    expect(isSuccessfulState(undefined)).toBe(false);
  });
});

describe('lostContextCause', () => {
  it('is nothing while the session is intact', () => {
    expect(
      lostContextCause({ state: 'cancelled', nativeState: 'ready', contextStatus: 'live' }),
    ).toBeUndefined();
  });

  it('blames a stop only when this stopped turn lost the session', () => {
    expect(
      lostContextCause({ state: 'cancelled', nativeState: 'lost', contextStatus: 'lost' }),
    ).toBe('stop');
    expect(lostContextCause({ state: 'failed', nativeState: 'lost', contextStatus: 'lost' })).toBe(
      'run',
    );
  });

  it('names the sandbox when the newest turn ran and kept the session', () => {
    expect(
      lostContextCause({ state: 'cancelled', nativeState: 'lost', contextStatus: 'live' }),
    ).toBe('sandbox');
    expect(
      lostContextCause({ state: 'needs_review', nativeState: 'lost', contextStatus: 'restored' }),
    ).toBe('sandbox');
  });

  it('names no cause for a turn that never ran, or one a later turn followed', () => {
    expect(lostContextCause({ state: 'failed', nativeState: 'lost' })).toBe('unknown');
    expect(
      lostContextCause({ state: 'needs_review', nativeState: 'lost', contextStatus: 'live' }, true),
    ).toBe('unknown');
  });
});

describe('sandboxAsleep', () => {
  const idle = {
    nativeState: 'ready',
    residentState: 'stopped',
    state: 'needs_review',
    conversationState: 'idle',
  } as const;

  it('is a stopped sandbox whose session is saved, with nothing running', () => {
    expect(sandboxAsleep(idle)).toBe(true);
  });

  it('is not a live process, a lost or new session, or a conversation with work', () => {
    expect(sandboxAsleep({ ...idle, residentState: 'live' })).toBe(false);
    expect(sandboxAsleep({ ...idle, nativeState: 'lost' })).toBe(false);
    expect(sandboxAsleep({ ...idle, nativeState: 'new' })).toBe(false);
    expect(sandboxAsleep({ ...idle, conversationState: 'queued' })).toBe(false);
    expect(sandboxAsleep({ ...idle, state: 'running' })).toBe(false);
  });
});
