import { vi } from 'vitest';

/**
 * Fakes every timer and clock that polls and the shared clock run on, and lets `findBy…` and
 * `waitFor` move them. Testing Library does so only where it finds a `jest`; without one, it waits
 * for a timer that no longer runs.
 */
export function fakePollTimers() {
  vi.useFakeTimers({
    toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout', 'Date', 'performance'],
  });
  vi.stubGlobal('jest', { advanceTimersByTime: (ms: number) => vi.advanceTimersByTime(ms) });
}
