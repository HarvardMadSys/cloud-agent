import type { AdminRunFilters } from '@/lib/api/adminRuns';

const KEYS = ['user_id', 'model', 'runtime', 'repo', 'state', 'host'] as const;

/** Reject broken links instead of silently widening the selection. */
export function conversationLink(
  query: string,
  requireWindow = true,
): {
  filters: AdminRunFilters | null;
  error: string | null;
  linked: boolean;
} {
  const params = new URLSearchParams(query);
  for (const key of params.keys()) {
    if (key !== 'since' && key !== 'until' && !(KEYS as readonly string[]).includes(key)) {
      return { filters: null, error: `Unsupported filter: ${key}`, linked: true };
    }
  }
  if (!params.size) return { filters: null, error: null, linked: false };
  const since = params.get('since');
  const until = params.get('until');
  if ((requireWindow || since || until) && (!since || !until)) {
    return { filters: null, error: 'This link is missing one end of its window.', linked: true };
  }
  if (since && until && !(Date.parse(since) < Date.parse(until))) {
    return { filters: null, error: 'This link has an empty or inverted window.', linked: true };
  }
  const filters: AdminRunFilters = {};
  if (since && until) Object.assign(filters, { since, until });
  for (const key of KEYS) {
    const value = params.get(key);
    if (value) Object.assign(filters, { [key]: value });
  }
  return { filters, error: null, linked: true };
}

/** The levels Activity lists. */
const LEVEL_KEYS = ['sandboxes', 'sessions', 'turns'] as const;
type ActivityLevel = (typeof LEVEL_KEYS)[number];

/** The windows the Turn created control offers, in days back from now. */
const WINDOW_DAYS = [7, 30, 90];
const DEFAULT_DAYS = 7;

/**
 * Re-anchor a window of a given length at an instant.
 *
 * The length is taken from the window on screen rather than from the preset
 * control: the control reads "Custom" for a linked or a grown-old window, and
 * a preset key is not a number of days.
 */
export function windowOfLength(
  length: number,
  keep: AdminRunFilters = {},
  now: Date = new Date(),
): AdminRunFilters {
  return {
    ...keep,
    since: new Date(now.getTime() - length).toISOString(),
    until: now.toISOString(),
    limit: 50,
  };
}

export function windowFilters(
  days: number,
  keep: AdminRunFilters = {},
  now: Date = new Date(),
): AdminRunFilters {
  return windowOfLength(days * 86_400_000, keep, now);
}

const DEFAULT_WINDOW_MS = DEFAULT_DAYS * 86_400_000;

/** How long the applied window is, read from the window itself. */
function windowLength(filters: AdminRunFilters): number {
  const span = Date.parse(filters.until ?? '') - Date.parse(filters.since ?? '');
  return Number.isFinite(span) && span > 0 ? span : DEFAULT_WINDOW_MS;
}

/**
 * The selection a Refresh reads. A linked window is absolute and stays as linked. Any other window
 * keeps its own length and re-anchors at now, which is what refreshing a list is for.
 */
export function refreshedWindow(current: ActivitySelection): ActivitySelection {
  if (current.days === null) return current;
  return { ...current, filters: windowOfLength(windowLength(current.filters), current.filters) };
}

/**
 * What Activity shows, as its address bar keeps it, so Back from a session or
 * a turn, a reload or a shared link opens the same rows.
 *
 * `days` is a window chosen on the page: it is kept as a length and anchored
 * at now whenever the page opens again. A window a link brings is absolute and
 * stays as linked: `days` is null and `since` and `until` are kept instead.
 */
export interface ActivitySelection {
  level: ActivityLevel;
  days: number | null;
  filters: AdminRunFilters;
  /** Why the query cannot be read; the page shows it instead of rows. */
  error: string | null;
}

/** The selection a query asks for: `level`, then `days` or a linked window, then filters. */
export function selectionFromQuery(query: string, now: Date = new Date()): ActivitySelection {
  const params = new URLSearchParams(query);
  const level = LEVEL_KEYS.find((key) => key === params.get('level')) ?? 'sessions';
  const days = params.get('days');
  params.delete('level');
  params.delete('days');
  if (days === null) {
    // A link with an absolute window, or no selection at all.
    const link = conversationLink(params.toString());
    if (link.filters)
      return { level, days: null, filters: { ...link.filters, limit: 50 }, error: null };
    return {
      level,
      days: DEFAULT_DAYS,
      filters: windowFilters(DEFAULT_DAYS, {}, now),
      error: link.error,
    };
  }
  const length = Number(days);
  const rest = conversationLink(params.toString(), false);
  if (!WINDOW_DAYS.includes(length) || params.has('since') || params.has('until')) {
    const error = 'This link has an unsupported window.';
    return { level, days: DEFAULT_DAYS, filters: windowFilters(DEFAULT_DAYS, {}, now), error };
  }
  return {
    level,
    days: length,
    filters: windowFilters(length, rest.filters ?? {}, now),
    error: rest.error,
  };
}

/**
 * The query for a selection, leaving out the default level and window; null for a link that cannot
 * be read, which stays in the address.
 */
export function queryFromSelection({
  level,
  days,
  filters,
  error,
}: ActivitySelection): string | null {
  if (error) return null;
  const params = new URLSearchParams();
  if (level !== 'sessions') params.set('level', level);
  const chosen = KEYS.filter((key) => filters[key]);
  if (days === null) {
    params.set('since', filters.since ?? '');
    params.set('until', filters.until ?? '');
  } else if (days !== DEFAULT_DAYS || chosen.length) {
    // A filter is never written without its window: a link without one is refused.
    params.set('days', String(days));
  }
  for (const key of chosen) params.set(key, String(filters[key]));
  return params.toString();
}
