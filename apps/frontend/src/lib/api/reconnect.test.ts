// The waits before a stream reconnects: random in the upper half of a ceiling,
// after any floor the server set with `Retry-After`.
import { afterEach, describe, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';

import { reconnectDelay, RETRY_AFTER_MAX_MS, retryAfterMs, StreamRefusedError } from './reconnect';
import { drawReconnectsAt } from './reconnectTestSupport';

afterEach(() => {
  vi.useRealTimers();
});

describe('reconnectDelay', () => {
  it('spreads whole-millisecond waits over the floor plus the upper half of the ceiling', () => {
    const waits = Array.from({ length: 2_000 }, () => reconnectDelay(1_000, 5_000));

    expect(waits.every((wait) => Number.isInteger(wait) && wait >= 5_500 && wait <= 6_000)).toBe(
      true,
    );
    // Uniform over the range, so tabs that drew together land far apart.
    expect(Math.min(...waits)).toBeLessThan(5_600);
    expect(Math.max(...waits)).toBeGreaterThan(5_900);
  });

  it.each([
    [0, 5_500],
    [0.5, 5_750],
    [1, 6_000],
  ])('puts a draw at %f of its range at %i ms', (fraction, wait) => {
    drawReconnectsAt(fraction);
    expect(reconnectDelay(1_000, 5_000)).toBe(wait);
  });

  it('waits only the draw when there is no floor', () => {
    drawReconnectsAt(0.25);
    expect(reconnectDelay(30_000)).toBe(18_750);
  });
});

describe('retryAfterMs', () => {
  const answer = (status: number, retryAfter?: string) =>
    new Response(null, {
      status,
      headers: retryAfter === undefined ? {} : { 'Retry-After': retryAfter },
    });

  it.each([
    [429, '5', 5_000],
    [503, '5', 5_000],
    [503, ' 12 ', 12_000],
    [429, '0', 0],
    [429, '3600', RETRY_AFTER_MAX_MS],
    [429, 'soon', 0],
    [429, undefined, 0],
    [502, '5', 0],
    [500, '5', 0],
  ])('reads a %i with Retry-After %j as %i ms', (status, retryAfter, wait) => {
    expect(retryAfterMs(answer(status, retryAfter))).toBe(wait);
  });

  it('reads a date as the time left until it, and a date gone by as no wait', () => {
    vi.useFakeTimers({ now: new Date('2026-11-29T12:00:00Z') });

    expect(retryAfterMs(answer(503, 'Sun, 29 Nov 2026 12:00:10 GMT'))).toBe(10_000);
    expect(retryAfterMs(answer(503, 'Sun, 29 Nov 2026 11:59:50 GMT'))).toBe(0);
  });
});

describe('StreamRefusedError', () => {
  it('keeps what the server answered, with the wait it asked for', () => {
    const answer = new APIError('too_many_streams', 'Close a tab or two.', 429, { limit: 24 });
    const refusal = new StreamRefusedError(answer, 5_000);

    expect(refusal).toBeInstanceOf(APIError);
    expect(refusal).toMatchObject({
      name: 'StreamRefusedError',
      code: 'too_many_streams',
      message: 'Close a tab or two.',
      statusCode: 429,
      details: { limit: 24 },
      retryAfterMs: 5_000,
    });
  });
});
