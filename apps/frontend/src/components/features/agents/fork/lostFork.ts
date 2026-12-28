import { pause, reconnectDelay } from '@/lib/api/reconnect';
import { isUnanswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

/** The ceilings of the waits between two requests; the last one repeats. */
const WAITS_MS = [2_000, 4_000, 8_000, 15_000];
/** By then the service has given up a Fork that nothing works on, unless the chat has plugins. */
const GIVE_UP_MS = 15 * 60_000;

const stillMade = (cause: unknown) =>
  cause instanceof APIError && cause.code === 'fork_in_progress';

/**
 * Ask again for a Fork whose answer was lost, until the service says what became of it: it may
 * still be made. `ask` sends the same request under the same id, so no second one is made. Any
 * other failure (`cause`) is thrown on.
 */
export async function askUntilAnswered<T>(ask: () => Promise<T>, cause: unknown): Promise<T> {
  if (!isUnanswered(cause)) throw cause;
  const until = Date.now() + GIVE_UP_MS;
  for (let asked = 0; ; asked += 1) {
    await pause(reconnectDelay(WAITS_MS[Math.min(asked, WAITS_MS.length - 1)]));
    try {
      return await ask();
    } catch (next: unknown) {
      if (Date.now() >= until || !(isUnanswered(next) || stillMade(next))) throw next;
    }
  }
}
