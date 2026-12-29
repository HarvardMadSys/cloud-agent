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
/** The reads a task needs at least: its turn, its conversation and a page of its trajectory. */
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

/** What this page has counted, whichever pace noted it. */
let own: Kept = { sent: [], refusedAt: 0 };
/** The requests in `own` by name and start: a new observer hears again of those before it. */
const noted = new Map<string, number>();

/** What is known now, by this page alone where the browser keeps nothing. */
function known(now: number): Kept {
  const shared = kept(now);
  const mine = own.sent.filter((at) => at > now - PACE_SPAN_MS);
  return {
    sent: shared.sent.length >= mine.length ? shared.sent : mine,
    refusedAt: Math.max(shared.refusedAt, own.refusedAt),
  };
}

function keep(sent: readonly number[], refusedAt: number): void {
  const before = known(Date.now());
  own = {
    sent: [...before.sent, ...sent].sort((a, b) => a - b),
    refusedAt: Math.max(before.refusedAt, refusedAt),
  };
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(own));
  } catch {
    // `own` has them.
  }
}

export interface ReadsPace {
  /** How long to wait before `reads` more are sent, 0 for not at all. */
  rest: (reads: number) => number;
  /** A task is read from now until the function returned is called. */
  begin: () => () => void;
  /** A read was refused for being one too many, which not every browser has on record. */
  refused: () => void;
  stop: () => void;
}

export function createReadsPace(): ReadsPace {
  let underWay = 0;

  function note(entries: readonly PerformanceEntry[]): void {
    const api = new URL(`${agentApiBase}/`, location.href).href;
    const seen = (entries as PerformanceResourceTiming[]).filter(
      ({ initiatorType, name, startTime }) =>
        initiatorType === 'fetch' && name.startsWith(api) && !noted.has(`${startTime} ${name}`),
    );
    if (!seen.length) return;
    for (const { name, startTime } of seen) noted.set(`${startTime} ${name}`, startTime);
    // One this old counts no longer, so it may be noted twice.
    const old = performance.now() - PACE_SPAN_MS;
    for (const [key, startTime] of noted) if (startTime < old) noted.delete(key);
    const now = Date.now();
    const at = (time: number) => Math.min(now, Math.round(performance.timeOrigin + time));
    const refused = seen.filter(({ responseStatus }) => responseStatus === 429);
    keep(
      seen.map(({ startTime }) => at(startTime)),
      Math.max(0, ...refused.map(({ responseEnd }) => at(responseEnd))),
    );
  }

  const observer =
    typeof PerformanceObserver === 'undefined'
      ? undefined
      : new PerformanceObserver((list) => note(list.getEntries()));
  observer?.observe({ type: 'resource', buffered: true });

  return {
    rest: (reads) => {
      const now = Date.now();
      const { sent, refusedAt } = known(now);
      if (now < refusedAt + REFUSED_REST_MS) return refusedAt + REFUSED_REST_MS - now;
      const budget = now < refusedAt + LIMITED_FOR_MS ? LIMITED_REQUESTS : PACE_REQUESTS;
      const over = sent.length + underWay * READS_PER_TASK + reads - budget;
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
    refused: () => keep([], Date.now()),
    stop: () => observer?.disconnect(),
  };
}
