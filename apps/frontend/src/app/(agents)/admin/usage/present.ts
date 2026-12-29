// Which turns the Usage page reads, and where its links lead. Not in `page.tsx`, because Next
// type-checks a page's exports.

import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import { shortDay } from './dashboard';

/** The longest identity an exact filter accepts; longer keys cannot be linked. */
export const MAX_FILTER_LENGTH = 256;

interface UsagePreset {
  key: string;
  label: string;
  days: number;
}

/** What Activity offers. */
export const PRESETS: UsagePreset[] = [
  { key: '7', label: 'Last 7 days', days: 7 },
  { key: '30', label: 'Last 30 days', days: 30 },
  { key: '90', label: 'Last 90 days', days: 90 },
];

/** What the page itself offers. */
export const PERIODS: UsagePreset[] = [{ key: '1', label: 'Last 24 hours', days: 1 }, ...PRESETS];

const DAY_MS = 86_400_000;
export const IDENTITY_KEYS = ['user_id', 'model', 'runtime', 'repo'] as const;
const WINDOW_KEYS = ['since', 'until'] as const;
const QUERY_KEYS = [...WINDOW_KEYS, ...IDENTITY_KEYS] as const;

/** Absolute, so a copied link and a refresh agree. */
export function windowFor(days: number, now: Date = new Date()): AdminUsageFilters {
  return {
    since: new Date(now.getTime() - days * DAY_MS).toISOString(),
    until: now.toISOString(),
  };
}

/** The UTC day of an instant, as a date field holds it. */
const utcDay = (time: number) => new Date(time).toISOString().slice(0, 10);

/** The first and the last UTC day of a window, whole or not. */
export function daysOf({ since, until }: AdminUsageFilters): [first: string, last: string] {
  return [utcDay(Date.parse(since ?? '')), utcDay(Date.parse(until ?? '') - 1)];
}

/** A day before it is one whose year is still being typed, as 0202 is. */
const FIRST_DAY = '2000-01-01';
/** What the server answers for at once. */
const MAX_DAYS = 90;

const isDay = (value: string) => /^\d{4}-\d\d-\d\d$/.test(value) && value >= FIRST_DAY;

/** Why the days that two date fields hold are no window, or null. */
export function daysProblem(first: string, last: string, now: Date = new Date()): string | null {
  const today = utcDay(now.getTime());
  if (!isDay(first) || !isDay(last)) return 'Type both days in full.';
  if (first > last) return 'From is after To.';
  if (last > today) return `To is after today, ${shortDay(today)} UTC.`;
  if ((Date.parse(last) - Date.parse(first)) / DAY_MS >= MAX_DAYS)
    return `Choose at most ${MAX_DAYS} days.`;
  return null;
}

/** Whole UTC days, `daysProblem` having found none. Today's part ends now. */
export function daysWindow(first: string, last: string, now: Date = new Date()): AdminUsageFilters {
  return {
    since: new Date(first).toISOString(),
    until: new Date(Math.min(Date.parse(last) + DAY_MS, now.getTime())).toISOString(),
  };
}

const startsDay = (value = '') => Date.parse(value) % DAY_MS === 0;

/** The first day of whole days that end now, which is what stays of them on a refresh. */
export function openDays(filters: AdminUsageFilters): string | null {
  return startsDay(filters.since) && !startsDay(filters.until) ? daysOf(filters)[0] : null;
}

/** `09:30 to 14:00 UTC`, for a window that starts or ends within a day. */
export function windowTimes({ since, until }: AdminUsageFilters): string | null {
  if (startsDay(since) && startsDay(until)) return null;
  const [start, end] = [since, until].map((value) => new Date(value ?? '').toISOString());
  return `${start.slice(11, 16)} to ${end.slice(11, 16)} UTC`;
}

interface QuerySelection {
  /** Null when the URL asked for nothing usable. */
  filters: AdminUsageFilters | null;
  error: string | null;
  /** True when the URL named a selection, usable or not. */
  linked: boolean;
}

/**
 * An unusable window is an error, not a default one, and an unknown parameter is refused rather
 * than dropped: either would answer for a different cohort than the one linked. Only a URL with no
 * selection falls back.
 */
export function selectionFromQuery(query: string): QuerySelection {
  const params = new URLSearchParams(query);
  const unknown = [...params.keys()].filter(
    (key) => !(QUERY_KEYS as readonly string[]).includes(key),
  );
  if (unknown.length) {
    return { filters: null, error: `Unsupported filter: ${unknown[0]}`, linked: true };
  }
  const filters: AdminUsageFilters = {};
  for (const key of QUERY_KEYS) {
    const value = params.get(key) ?? undefined;
    if (value) filters[key] = value;
  }
  const named = Object.keys(filters).length > 0;
  if (!named) return { filters: null, error: null, linked: false };
  if (!filters.since || !filters.until) {
    return { filters: null, error: 'This link is missing one end of its window.', linked: true };
  }
  if (!(Date.parse(filters.since) < Date.parse(filters.until))) {
    return { filters: null, error: 'This link has an empty or inverted window.', linked: true };
  }
  return { filters, error: null, linked: true };
}

// How stale a window's end may be and still count as the preset it looks like.
const PRESET_TOLERANCE_MS = 5 * 60_000;

/**
 * Which preset, if any, the window is. One that only has a preset's length is custom: re-anchoring
 * a week that ended last Tuesday would silently move the selection.
 */
export function presetKey(
  filters: AdminUsageFilters,
  now: Date = new Date(),
  presets: UsagePreset[] = PRESETS,
): string {
  const since = filters.since;
  const until = filters.until;
  if (!since || !until) return 'custom';
  const span = Date.parse(until) - Date.parse(since);
  for (const preset of presets) {
    if (Math.abs(span - preset.days * DAY_MS) >= 1000) continue;
    if (Math.abs(now.getTime() - Date.parse(until)) < PRESET_TOLERANCE_MS) return preset.key;
  }
  return 'custom';
}

interface RunsTarget {
  dimension: 'user_id' | 'model' | 'day';
  value?: string | null;
  since?: string;
  until?: string;
}

function selectionParams(filters: AdminUsageFilters): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value);
  }
  return params;
}

export function usageQuery(filters: AdminUsageFilters): string {
  return selectionParams(filters).toString();
}

export function activityHref(filters: AdminUsageFilters): string {
  return `/admin/activity?${selectionParams(filters)}`;
}

/** Null when the Activity filter cannot express the key, rather than a link to a wider set. */
export function runsHref(filters: AdminUsageFilters, row: RunsTarget): string | null {
  const params = selectionParams(filters);
  if (row.dimension === 'day') {
    if (!row.since || !row.until) return null;
    params.set('since', row.since);
    params.set('until', row.until);
  } else {
    const value = row.value;
    if (!value || value.length > MAX_FILTER_LENGTH) return null;
    params.set(row.dimension, value);
  }
  return `/admin/activity?${params}`;
}
