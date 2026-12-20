// The Admin measurements page's selection and the URL that carries it.
//
// Separate from `page.tsx` for the same reason as `present.ts`: Next
// type-checks a page's exports. The turn page builds its link to a sample
// with these too. Nothing here fetches or renders.

import { outcomeLabel } from './present';

/** The route this page owns, for links and for writing its own selection back. */
export const MEASUREMENTS_PATH = '/admin/measurements';

export interface MeasurementSelection {
  /**
   * The run the page is about; null means the newest one, or every run for a
   * link that names records.
   */
  run: string | null;
  /** The one sample expanded in the list. */
  measurement: string | null;
  operation: string[];
  request_kind: string[];
  coverage_scope: string[];
  outcome: string | null;
  /** null means either state; false means partial only and is significant. */
  collection_complete: boolean | null;
  job_id: string | null;
  thread_id: string | null;
  /**
   * One execution's startup records. Kept as the raw text the URL carries,
   * because an unparseable value is a link this page cannot serve and must
   * say so rather than quietly reading every attempt.
   */
  attempt_id: string | null;
  /** Every request of one logical interaction, such as a single terminal open. */
  interaction_id: string | null;
}

export const EMPTY_SELECTION: MeasurementSelection = {
  run: null,
  measurement: null,
  operation: [],
  request_kind: [],
  coverage_scope: [],
  outcome: null,
  collection_complete: null,
  job_id: null,
  thread_id: null,
  attempt_id: null,
  interaction_id: null,
};

/** The one-value query parameters of the page's own selection. */
const SINGLE_KEYS = [
  'run',
  'measurement',
  'outcome',
  'collection_complete',
  'job_id',
  'thread_id',
  'attempt_id',
  'interaction_id',
] as const;

/** The repeatable ones. A comma-joined value would name one operation that does not exist. */
const REPEATED_KEYS = ['operation', 'request_kind', 'coverage_scope'] as const;

/**
 * Accepted and dropped. The list used to page through the URL; a cursor is a
 * position, not a filter, so an old link that carries one still opens -- at
 * the first page -- rather than failing.
 */
const IGNORED_KEYS = ['after'];

const QUERY_KEYS: readonly string[] = [...SINGLE_KEYS, ...REPEATED_KEYS, ...IGNORED_KEYS];

/**
 * Parse one attempt id, or explain why this page will not read it.
 *
 * The API takes a non-negative integer and this page must not send anything
 * else: an unparseable value dropped on the way out would read every attempt
 * while the address bar still said one.
 */
export function parseAttemptId(value: string): { attemptId: number | null; error: string | null } {
  const trimmed = value.trim();
  if (!trimmed) return { attemptId: null, error: null };
  const parsed = Number(trimmed);
  if (!/^\d+$/.test(trimmed) || !Number.isSafeInteger(parsed)) {
    return {
      attemptId: null,
      error: `This link asks for attempt_id=${trimmed}, which is not an attempt number.`,
    };
  }
  return { attemptId: parsed, error: null };
}

/**
 * Read the page's selection out of its URL.
 *
 * A parameter this page cannot express is an error, not something to ignore:
 * dropping it would answer a wider question than the link asked, and the
 * reader would have no way to see that had happened.
 */
export function selectionFromQuery(query: string): {
  selection: MeasurementSelection;
  error: string | null;
} {
  const params = new URLSearchParams(query);
  const unknown = [...params.keys()].filter((key) => !QUERY_KEYS.includes(key));
  if (unknown.length) {
    return { selection: EMPTY_SELECTION, error: `Unsupported filter: ${unknown[0]}.` };
  }
  const complete = params.get('collection_complete');
  if (complete !== null && complete !== 'true' && complete !== 'false') {
    return {
      selection: EMPTY_SELECTION,
      error: `This link asks for collection_complete=${complete}, which is not true or false.`,
    };
  }
  const attempt = parseAttemptId(params.get('attempt_id') ?? '');
  if (attempt.error) return { selection: EMPTY_SELECTION, error: attempt.error };
  const selection: MeasurementSelection = {
    ...EMPTY_SELECTION,
    run: params.get('run'),
    measurement: params.get('measurement'),
    operation: params.getAll('operation').filter(Boolean),
    request_kind: params.getAll('request_kind').filter(Boolean),
    coverage_scope: params.getAll('coverage_scope').filter(Boolean),
    outcome: params.get('outcome'),
    collection_complete: complete === null ? null : complete === 'true',
    job_id: params.get('job_id'),
    thread_id: params.get('thread_id'),
    attempt_id: params.get('attempt_id'),
    interaction_id: params.get('interaction_id'),
  };
  // An empty string is how a URL spells "absent"; keep it out of the selection
  // so a link with `?run=` cannot become a run named "".
  for (const key of SINGLE_KEYS) {
    if (selection[key] === '') selection[key] = null;
  }
  return { selection, error: null };
}

/** A selection as a query string, in one canonical order, without the `?`. */
export function selectionQuery(selection: MeasurementSelection): string {
  const params = new URLSearchParams();
  for (const key of SINGLE_KEYS) {
    const value = selection[key];
    if (value === null || value === '') continue;
    // `collection_complete` is two states rather than free text, and `false`
    // is a selection: it is written, not dropped as a falsy value.
    params.set(key, typeof value === 'boolean' ? String(value) : value);
  }
  for (const key of REPEATED_KEYS) {
    for (const value of selection[key]) {
      if (value) params.append(key, value);
    }
  }
  return params.toString();
}

/**
 * Serialize a selection into a link.
 *
 * The pathname is passed rather than assumed: a deployment mounted under a
 * base path keeps its prefix, which native history does not add.
 */
export function selectionHref(pathname: string, selection: MeasurementSelection): string {
  const query = selectionQuery(selection);
  return query ? `${pathname}?${query}` : pathname;
}

/**
 * Whether the selection names particular records rather than a run.
 *
 * Such a link -- the turn page's "every record for this attempt" -- is read
 * across every run, because the reader asked for those records wherever they
 * are, not for the newest run's.
 */
export function namesRecords(selection: MeasurementSelection): boolean {
  return Boolean(
    selection.job_id || selection.thread_id || selection.attempt_id || selection.interaction_id,
  );
}

interface FilterChip {
  /** The selection fields removing this chip clears. */
  clear: Partial<MeasurementSelection>;
  label: string;
}

/**
 * Every filter the operation menu does not show, as a removable chip.
 *
 * These arrive by link -- from the turn page, or from a sample's own "every
 * request of this terminal opening" -- and must stay visible for as long as
 * they narrow the list, or the list would look like the whole run.
 */
export function filterChips(selection: MeasurementSelection): FilterChip[] {
  const chips: FilterChip[] = [];
  if (selection.job_id) chips.push({ clear: { job_id: null }, label: `Turn ${selection.job_id}` });
  if (selection.attempt_id) {
    chips.push({ clear: { attempt_id: null }, label: `Startup #${selection.attempt_id}` });
  }
  if (selection.thread_id) {
    chips.push({ clear: { thread_id: null }, label: `Session ${selection.thread_id}` });
  }
  if (selection.interaction_id) {
    chips.push({
      clear: { interaction_id: null },
      label: `Interaction ${selection.interaction_id}`,
    });
  }
  if (selection.request_kind.length) {
    chips.push({
      clear: { request_kind: [] },
      label: `Request ${selection.request_kind.join(', ')}`,
    });
  }
  if (selection.coverage_scope.length) {
    chips.push({
      clear: { coverage_scope: [] },
      label: `Scope ${selection.coverage_scope.join(', ')}`,
    });
  }
  if (selection.outcome) {
    chips.push({ clear: { outcome: null }, label: `Result ${outcomeLabel(selection.outcome)}` });
  }
  if (selection.collection_complete !== null) {
    chips.push({
      clear: { collection_complete: null },
      label: selection.collection_complete ? 'Fully measured only' : 'Partly measured only',
    });
  }
  return chips;
}
