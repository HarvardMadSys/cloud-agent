import type { AdminRunFilters } from '@/lib/api/adminRuns';

import { heldTo, type Picked } from './turnSteps';

const KEYS = ['user_id', 'model', 'runtime', 'repo', 'state', 'host'] as const;

function windowError(since: string | null, until: string | null, required: boolean) {
  if (!since || !until)
    return required || since || until ? 'This link is missing one end of its window.' : null;
  if (Date.parse(since) < Date.parse(until)) return null;
  return 'This link has an empty or inverted window.';
}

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
  const error = windowError(since, until, requireWindow);
  if (error) return { filters: null, error, linked: true };
  const filters: AdminRunFilters = {};
  if (since && until) Object.assign(filters, { since, until });
  for (const key of KEYS) {
    const value = params.get(key);
    if (value) Object.assign(filters, { [key]: value });
  }
  return { filters, error: null, linked: true };
}

/** The lists of Activity. The page calls sessions tasks; addresses keep the word they had. */
const LEVEL_KEYS = ['sessions', 'turns'] as const;
export type ActivityLevel = (typeof LEVEL_KEYS)[number];

/** The windows the period control offers, in days back from now. */
const WINDOW_DAYS = [1, 7, 30, 90, 365];
const DEFAULT_DAYS = 7;
/** Holds every turn that is not over yet: the server reads windows of up to 366 days. */
const LONGEST_DAYS = 365;
export const UNFINISHED: readonly (string | null)[] = ['queued', 'running'];

/**
 * Re-anchor a window of a given length at an instant.
 *
 * The length is taken from the window on screen rather than from the preset
 * control: the control reads "Custom" for a linked or a grown-old window, and
 * a preset key is not a number of days.
 */
function windowOfLength(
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

function windowFilters(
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
  /** The hours of the period that were pressed in the chart, which the rows are held to. */
  picked: Picked | null;
  /** Why the query cannot be read; the page shows it instead of rows. */
  error: string | null;
}

/**
 * The selection a query asks for: `level`, then `days` or a linked window, then filters. The turns
 * that run or wait now need no window: a link to them has all of them, whenever they were created.
 */
export function selectionFromQuery(query: string, now: Date = new Date()): ActivitySelection {
  const params = new URLSearchParams(query);
  const [from, to] = ['from', 'to'].map((key) => Date.parse(params.get(key) ?? ''));
  // Hours that cannot be read leave the whole period.
  const picked =
    from < to ? { since: new Date(from).toISOString(), until: new Date(to).toISOString() } : null;
  params.delete('from');
  params.delete('to');
  return { ...periodFromQuery(params, now), picked };
}

function periodFromQuery(params: URLSearchParams, now: Date): Omit<ActivitySelection, 'picked'> {
  const level = LEVEL_KEYS.find((key) => key === params.get('level')) ?? 'sessions';
  const unfinished =
    UNFINISHED.includes(params.get('state')) && !params.has('since') && !params.has('until');
  const days = params.get('days') ?? (unfinished ? String(LONGEST_DAYS) : null);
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
  picked,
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
  if (picked) {
    params.set('from', picked.since);
    params.set('to', picked.until);
  }
  return params.toString();
}

/** What Activity opens with, at this level. */
export const unfiltered = (level: ActivityLevel): ActivitySelection => ({
  ...selectionFromQuery(''),
  level,
});

/** Whether anything but the default window leaves rows out. */
export const isNarrowed = ({ days, filters, picked }: ActivitySelection): boolean =>
  days !== DEFAULT_DAYS || picked !== null || KEYS.some((key) => filters[key]);

/** The selection with other filters and the same window. A broken link ends with the change. */
export const withFilters = (
  current: ActivitySelection,
  change: Partial<AdminRunFilters>,
): ActivitySelection => ({ ...current, error: null, filters: { ...current.filters, ...change } });

/** The selection held to some hours of its period, or to all of it. */
export const withPicked = (
  current: ActivitySelection,
  picked: Picked | null,
): ActivitySelection => ({ ...current, picked });

/**
 * What the rows are read with. The first and the last hours of a period move with now as it does,
 * so rows are kept under its length and the hours, where a Refresh and Back find them.
 */
export const rowsOf = ({ days, filters, picked }: ActivitySelection) => ({
  days: picked && days !== null ? `${days}, ${picked.since} to ${picked.until}` : days,
  filters: heldTo(filters, picked),
});

/** The selection over the last so many days, with the same filters. */
export const withDays = (current: ActivitySelection, days: number): ActivitySelection => ({
  ...current,
  days,
  picked: null,
  error: null,
  filters: windowFilters(days, current.filters),
});
