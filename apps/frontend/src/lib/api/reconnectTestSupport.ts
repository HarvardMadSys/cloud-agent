import { onTestFinished, vi } from 'vitest';

/**
 * Put every reconnect wait (`reconnectDelay`) at `fraction` of its random part
 * for one test: 0 waits only the floor, and 1 the whole ceiling, which is the
 * fixed schedule the streams kept before their waits were drawn at random.
 * `Math.random` comes back when the test finishes.
 */
export function drawReconnectsAt(fraction: number): void {
  const spy = vi.spyOn(Math, 'random').mockReturnValue(Math.min(fraction, 1 - Number.EPSILON));
  onTestFinished(() => spy.mockRestore());
}
