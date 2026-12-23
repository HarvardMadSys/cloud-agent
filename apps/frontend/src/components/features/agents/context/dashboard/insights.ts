// What the recorded requests say about where the context is heading: how fast it has grown, how far
// that goes in the reported window, and which requests added the most. All of it is counted from
// the sizes the provider reported; only the category a jump is put down to is an estimate.

import type { ContextPointApi } from '@/lib/api/agents';

/** Requests the recent growth is taken over, and the fewest changes that say anything. */
const GROWTH_REQUESTS = 10;
const GROWTH_CHANGES_LEAST = 3;

export interface Growth {
  /** Mean change of the reported input from one request to the next. */
  perRequest: number;
  /** Requests the mean is over. */
  requests: number;
  /** Requests like these that still fit the reported window; null when nothing says so. */
  room: number | null;
}

type Sized = Pick<ContextPointApi, 'prompt_tokens' | 'context_window' | 'after_compaction'>;

/** The growth over the last requests since a compaction; null with too few that reported a size. */
export function recentGrowth(points: readonly Sized[]): Growth | null {
  const from = points.findLastIndex((point) => point.after_compaction);
  const recent = points.slice(Math.max(0, from)).slice(-(GROWTH_REQUESTS + 1));
  const sized = recent.filter((point) => point.prompt_tokens !== null);
  if (sized.length <= GROWTH_CHANGES_LEAST) return null;
  const last = sized[sized.length - 1];
  const size = last.prompt_tokens ?? 0;
  // A request that reported no size still added to the ones after it, and counts.
  const requests = recent.indexOf(last) - recent.indexOf(sized[0]);
  const perRequest = (size - (sized[0].prompt_tokens ?? 0)) / requests;
  const left = (last.context_window ?? 0) - size;
  const known = Boolean(last.context_window) && perRequest > 0 && left > 0;
  return { perRequest, requests, room: known ? Math.floor(left / perRequest) : null };
}

export interface Jump {
  point: ContextPointApi;
  tokens: number;
  /** The recorded category that grew the most; null when either request kept none. */
  category: string | null;
}

/** The requests whose reported input grew the most over the one before, the largest first. */
export function largestJumps(
  points: readonly ContextPointApi[],
  keys: readonly string[],
  most = 5,
): Jump[] {
  return points
    .map((point, i): Jump => {
      const before = i > 0 ? points[i - 1] : null;
      return { point, tokens: point.delta_tokens ?? 0, category: grownMost(point, before, keys) };
    })
    .filter((jump) => jump.tokens > 0)
    .sort((a, b) => b.tokens - a.tokens || a.point.index - b.point.index)
    .slice(0, most);
}

function grownMost(
  point: ContextPointApi,
  before: ContextPointApi | null,
  keys: readonly string[],
): string | null {
  const now = point.categories;
  const then = before?.categories;
  if (!now || !then) return null;
  let best: { key: string; by: number } | null = null;
  keys.forEach((key, k) => {
    const by = (now[k] ?? 0) - (then[k] ?? 0);
    if (by > 0 && by > (best?.by ?? 0)) best = { key, by };
  });
  return (best as { key: string } | null)?.key ?? null;
}
