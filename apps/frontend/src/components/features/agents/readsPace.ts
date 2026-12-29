// How fast tasks may be read ahead (`tasksAhead.ts`). A proxy in front of the service may allow a
// browser only so many requests in a few seconds, and reading ahead must not use up what the page
// itself needs. Most services have no such limit, and there a click soon after the page has loaded
// should find its task read. So the budget has room for one page, all its tasks and some clicks,
// and several reloads or tabs share it. Once an answer said that there were too many requests,
// reading ahead stops for a while and keeps to a small budget for a day. The browser's own record
// of requests is what is counted, which costs the first page no code.

import { agentApiBase } from '@/config/env';

/** The time a budget is for. */
export const PACE_SPAN_MS = 10_000;
/** The requests in that time, the page's own among them, that leave no room to read ahead. */
export const PACE_REQUESTS = 100;
/** The same once a request was refused in the last `LIMITED_FOR_MS`. */
export const LIMITED_REQUESTS = 24;
export const LIMITED_FOR_MS = 24 * 60 * 60_000;
/** How long nothing is read ahead after a refusal. */
export const REFUSED_REST_MS = 60_000;
/** The reads of one task: its turn, its conversation and its events. */
export const READS_PER_TASK = 3;
/** The least a wait lasts, while the reads under way are not on record yet. */
const SHORTEST_REST_MS = 250;
const STORE_KEY = 'cloud-agent:requests-sent';

interface Kept {
  /** When the requests of the last `PACE_SPAN_MS` were sent, by any tab. */
  sent: number[];
  /** When a request was last refused for being one too many. */
  refusedAt: number;
}

function kept(now: number): Kept {
  try {
    const { sent, refusedAt } = JSON.parse(localStorage.getItem(STORE_KEY) ?? '') as Kept;
    return {
      sent: sent.filter((at) => at > now - PACE_SPAN_MS && at <= now),
      refusedAt: refusedAt <= now ? refusedAt : 0,
    };
  } catch {
    // Nothing kept, or a browser that keeps nothing: then each page counts for itself.
    return { sent: [], refusedAt: 0 };
  }
}

export interface ReadsPace {
  /** How long to wait before another task is read, 0 for not at all. */
  rest: () => number;
  /** A task is read from now until the function returned is called. */
  begin: () => () => void;
  stop: () => void;
}

export function createReadsPace(): ReadsPace {
  let own: Kept = { sent: [], refusedAt: 0 };
  let underWay = 0;

  function note(entries: readonly PerformanceEntry[]): void {
    const api = new URL(`${agentApiBase}/`, location.href).href;
    const seen = (entries as PerformanceResourceTiming[]).filter(
      ({ initiatorType, name }) => initiatorType === 'fetch' && name.startsWith(api),
    );
    if (!seen.length) return;
    const now = Date.now();
    const before = kept(now);
    const at = (time: number) => Math.min(now, Math.round(performance.timeOrigin + time));
    const refused = seen.filter(({ responseStatus }) => responseStatus === 429);
    own = {
      sent: [...before.sent, ...seen.map(({ startTime }) => at(startTime))].sort((a, b) => a - b),
      refusedAt: Math.max(before.refusedAt, ...refused.map(({ responseEnd }) => at(responseEnd))),
    };
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(own));
    } catch {
      // `own` has them.
    }
  }

  const observer =
    typeof PerformanceObserver === 'undefined'
      ? undefined
      : new PerformanceObserver((list) => note(list.getEntries()));
  observer?.observe({ type: 'resource', buffered: true });

  return {
    rest: () => {
      const now = Date.now();
      const shared = kept(now);
      const refusedAt = Math.max(shared.refusedAt, own.refusedAt);
      if (now < refusedAt + REFUSED_REST_MS) return refusedAt + REFUSED_REST_MS - now;
      const mine = own.sent.filter((at) => at > now - PACE_SPAN_MS);
      const sent = shared.sent.length >= mine.length ? shared.sent : mine;
      const budget = now < refusedAt + LIMITED_FOR_MS ? LIMITED_REQUESTS : PACE_REQUESTS;
      const over = sent.length + (underWay + 1) * READS_PER_TASK - budget;
      if (over <= 0) return 0;
      const frees = sent[over - 1];
      return Math.max(SHORTEST_REST_MS, frees ? frees + PACE_SPAN_MS - now : 0);
    },
    begin: () => {
      underWay += 1;
      return () => {
        underWay -= 1;
      };
    },
    stop: () => observer?.disconnect(),
  };
}
