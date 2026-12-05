// How a long-lived stream waits before it connects again: the owner's change
// stream (`agentChanges.ts`), a turn's event stream (`agents/events.ts`), and
// the turn view opening that stream again (`useAgentJobs.ts`).
//
// Every wait is drawn at random. Tabs lose their streams at the same moments:
// a deploy that restarts the control plane drops all of them at once, and on a
// fixed schedule every tab would come back within about 100 ms of the others.
// The server's stream cap does not line them up again: it ends each stream at
// its own point in the last 135 seconds of its fifteen minutes.
//
// The draw is "equal jitter": half the ceiling, which doubles after each
// failure, plus a random part of the other half. No wait is longer than the
// fixed schedule's, and tabs that dropped together spread over half of each
// window. Anywhere from no wait to the ceiling ("full jitter") would spread
// them over all of it, but would halve the mean wait: a server that accepts
// each stream and drops it at once, so that the ceiling keeps starting over,
// or one down long enough for the ceiling to reach its cap, would then see
// twice the reconnects of the fixed schedule, where equal jitter brings a
// third more. When the server asks for a minimum with `Retry-After`, that
// minimum comes first and the draw is added after it, so tabs it refused
// together do not all return at that moment.

import { APIError } from '@/lib/utils/errors';

/**
 * The longest `Retry-After` honoured. The control plane asks for 5 s; a proxy
 * announcing a long outage must not leave a running turn without live output
 * for longer than this.
 */
export const RETRY_AFTER_MAX_MS = 60_000;

/**
 * A wait of `floorMs`, then one drawn uniformly between half of `ceilingMs`
 * and all of it, in whole milliseconds.
 */
export function reconnectDelay(ceilingMs: number, floorMs = 0): number {
  return floorMs + Math.ceil((ceilingMs * (1 + Math.random())) / 2);
}

/**
 * How long a 429 or a 503 asked the client to wait (`Retry-After`, in seconds
 * or as a date), in milliseconds, at most `RETRY_AFTER_MAX_MS`; 0 for any other
 * answer, or one that names no wait.
 */
export function retryAfterMs(resp: Response): number {
  if (resp.status !== 429 && resp.status !== 503) return 0;
  const value = resp.headers.get('Retry-After')?.trim() ?? '';
  const ms = /^\d+$/.test(value) ? Number(value) * 1_000 : Date.parse(value) - Date.now();
  return Number.isFinite(ms) ? Math.min(Math.max(ms, 0), RETRY_AFTER_MAX_MS) : 0;
}

/**
 * A stream request the server answered with an error status, and how long it
 * asked the client to wait before trying again.
 */
export class StreamRefusedError extends APIError {
  constructor(
    error: APIError,
    /** The server's `Retry-After`, read by `retryAfterMs`; 0 when it named none. */
    public readonly retryAfterMs: number,
  ) {
    super(error.code, error.message, error.statusCode, error.details);
    this.name = 'StreamRefusedError';
  }
}
