import { describe, expect, it } from 'vitest';

import { lostContextCause, sandboxAsleep } from './conversationJob';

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
