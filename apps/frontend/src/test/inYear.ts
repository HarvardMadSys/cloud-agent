import { afterEach, beforeEach, vi } from 'vitest';

/** The admin pages leave out the year of a date in this one or near. Timers and the clock run on. */
export function inYear(year: number): void {
  beforeEach(() => {
    const now = Date.UTC(year, 11, 30, 12);
    vi.useFakeTimers({ toFake: ['Date'], shouldAdvanceTime: true, now });
  });
  afterEach(() => void vi.useRealTimers());
}
