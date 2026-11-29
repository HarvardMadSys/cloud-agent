import { onTestFinished, vi } from 'vitest';

/**
 * Put every reconnect wait (`reconnectDelay`) at `fraction` of its random part
 * for one test: 0 waits the floor and half the ceiling, the least a wait can
 * be, and 1 the floor and the whole ceiling, which is the fixed schedule the
 * streams kept before their waits were drawn at random. `Math.random` comes
 * back when the test finishes.
 */
export function drawReconnectsAt(fraction: number): void {
  const spy = vi.spyOn(Math, 'random').mockReturnValue(Math.min(fraction, 1 - Number.EPSILON));
  onTestFinished(() => spy.mockRestore());
}
