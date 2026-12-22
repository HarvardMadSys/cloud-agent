// Which turns the Usage page reads, and where its links lead. Not in `page.tsx`, because Next
// type-checks a page's exports.

import type { AdminUsageFilters } from '@/lib/api/adminUsage';

/** The longest identity an exact filter accepts; longer keys cannot be linked. */
export const MAX_FILTER_LENGTH = 256;

interface UsagePreset {
  key: string;
  label: string;
  days: number;
}

export const PRESETS: UsagePreset[] = [
  { key: '7', label: 'Last 7 days', days: 7 },
  { key: '30', label: 'Last 30 days', days: 30 },
  { key: '90', label: 'Last 90 days', days: 90 },
];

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
export function presetKey(filters: AdminUsageFilters, now: Date = new Date()): string {
  const since = filters.since;
  const until = filters.until;
  if (!since || !until) return 'custom';
  const span = Date.parse(until) - Date.parse(since);
  for (const preset of PRESETS) {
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

export function urlFor(pathname: string, filters: AdminUsageFilters): string {
  // The current pathname keeps a base path, which native history does not add.
  return `${pathname}?${selectionParams(filters)}`;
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
