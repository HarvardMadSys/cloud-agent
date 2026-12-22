import { onTestFinished, vi } from 'vitest';

/**
 * For one test, put every reconnect wait at `fraction` of its random part: 0 is the least a wait
 * can be, 1 the whole ceiling.
 */
export function drawReconnectsAt(fraction: number): void {
  const spy = vi.spyOn(Math, 'random').mockReturnValue(Math.min(fraction, 1 - Number.EPSILON));
  onTestFinished(() => spy.mockRestore());
}
