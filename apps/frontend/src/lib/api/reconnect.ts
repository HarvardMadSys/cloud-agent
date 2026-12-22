// Every wait is drawn at random: a control-plane restart drops all tabs' streams at once, and on a
// fixed schedule they would return together. The draw is "equal jitter": half the ceiling plus a
// random part of the other half.

import { APIError } from '@/lib/utils/errors';

/**
 * A proxy announcing a long outage must not leave a running turn without live output for longer.
 */
export const RETRY_AFTER_MAX_MS = 60_000;

/** `floorMs`, then a uniform draw between half of `ceilingMs` and all of it. */
export function reconnectDelay(ceilingMs: number, floorMs = 0): number {
  return floorMs + Math.ceil((ceilingMs * (1 + Math.random())) / 2);
}

/** Wait `ms`, or until `signal` aborts. */
export function pause(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const finish = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', finish);
      resolve();
    };
    const timer = setTimeout(finish, ms);
    signal?.addEventListener('abort', finish, { once: true });
  });
}

/** The `Retry-After` of a 429 or a 503, at most `RETRY_AFTER_MAX_MS`; 0 when none is named. */
export function retryAfterMs(resp: Response): number {
  if (resp.status !== 429 && resp.status !== 503) return 0;
  const value = resp.headers.get('Retry-After')?.trim() ?? '';
  const ms = /^\d+$/.test(value) ? Number(value) * 1_000 : Date.parse(value) - Date.now();
  return Number.isFinite(ms) ? Math.min(Math.max(ms, 0), RETRY_AFTER_MAX_MS) : 0;
}

export class StreamRefusedError extends APIError {
  constructor(
    error: APIError,
    public readonly retryAfterMs: number,
  ) {
    super(error.code, error.message, error.statusCode, error.details);
    this.name = 'StreamRefusedError';
  }
}
