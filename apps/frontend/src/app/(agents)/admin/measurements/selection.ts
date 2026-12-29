// The page's selection and the URL that carries it. Not in `page.tsx`, because Next type-checks a
// page's exports.

import type { MeasurementFilters } from '@/lib/api/adminMeasurements';
import { LISTED_OPERATIONS, operationName, outcomeLabel } from './present';

export const MEASUREMENTS_PATH = '/admin/measurements';

export interface MeasurementSelection {
  /** Null means the newest run, or every run for a link that names records. */
  run: string | null;
  measurement: string | null;
  operation: string[];
  request_kind: string[];
  coverage_scope: string[];
  outcome: string | null;
  /** Null means either state; false means partial only. */
  collection_complete: boolean | null;
  job_id: string | null;
  thread_id: string | null;
  /**
   * The raw text the URL carries, because an unparseable value must be refused rather than dropped.
   */
  attempt_id: string | null;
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

/** A comma-joined value would name one operation that does not exist. */
const REPEATED_KEYS = ['operation', 'request_kind', 'coverage_scope'] as const;

const QUERY_KEYS: readonly string[] = [...SINGLE_KEYS, ...REPEATED_KEYS];

/**
 * An unparseable value dropped on the way out would read every attempt while the address bar still
 * said one.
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
 * A parameter this page cannot express is an error: dropping it would silently answer a wider
 * question.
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
  // A URL spells "absent" as an empty string; `?run=` must not become a run named "".
  for (const key of SINGLE_KEYS) {
    if (selection[key] === '') selection[key] = null;
  }
  return { selection, error: null };
}

export function selectionQuery(selection: MeasurementSelection): string {
  const params = new URLSearchParams();
  for (const key of SINGLE_KEYS) {
    const value = selection[key];
    if (value === null || value === '') continue;
    // `false` is a selection, not an absent value.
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
 * The pathname is passed so that a base path keeps its prefix, which native history does not add.
 */
/** What the samples of a selection are read with. */
export function sampleFilters(
  selection: MeasurementSelection,
  runId: string | null,
): MeasurementFilters {
  return {
    run_id: runId ?? undefined,
    operation: selection.operation,
    request_kind: selection.request_kind,
    coverage_scope: selection.coverage_scope,
    outcome: selection.outcome ?? undefined,
    collection_complete: selection.collection_complete ?? undefined,
    job_id: selection.job_id ?? undefined,
    thread_id: selection.thread_id ?? undefined,
    // The URL reader refuses an attempt id it cannot parse before anything is read, so this never
    // widens a read by dropping one.
    attempt_id: parseAttemptId(selection.attempt_id ?? '').attemptId ?? undefined,
    interaction_id: selection.interaction_id ?? undefined,
  };
}

export function selectionHref(pathname: string, selection: MeasurementSelection): string {
  const query = selectionQuery(selection);
  return query ? `${pathname}?${query}` : pathname;
}

/** Such a link is read across every run, not only the newest. */
export function namesRecords(selection: MeasurementSelection): boolean {
  return Boolean(
    selection.job_id || selection.thread_id || selection.attempt_id || selection.interaction_id,
  );
}

interface LinkedFilter {
  key: string;
  label: string;
  value: string;
  clear: Partial<MeasurementSelection>;
}

/**
 * The filters that no view of the list stands for. They arrive by link and must stay visible, or
 * the list would look like the whole run.
 */
export function linkedFilters(selection: MeasurementSelection): LinkedFilter[] {
  const { operation, request_kind, coverage_scope, outcome, collection_complete } = selection;
  const found: LinkedFilter[] = [];
  const add = (key: string, label: string, value: string, clear: Partial<MeasurementSelection>) =>
    found.push({ key, label, value, clear });
  if (operation.length > 1 || operation.some((name) => !LISTED_OPERATIONS.includes(name)))
    add('operation', 'Operation', operation.map(operationName).join(', '), { operation: [] });
  if (selection.job_id) add('job_id', 'Turn', selection.job_id, { job_id: null });
  if (selection.attempt_id)
    add('attempt_id', 'Startup', `#${selection.attempt_id}`, { attempt_id: null });
  if (selection.thread_id) add('thread_id', 'Task', selection.thread_id, { thread_id: null });
  if (selection.interaction_id)
    add('interaction_id', 'Interaction', selection.interaction_id, { interaction_id: null });
  if (request_kind.length)
    add('request_kind', 'Request', request_kind.join(', '), { request_kind: [] });
  if (coverage_scope.length)
    add('coverage_scope', 'Scope', coverage_scope.join(', '), { coverage_scope: [] });
  if (outcome) add('outcome', 'Result', outcomeLabel(outcome), { outcome: null });
  if (collection_complete !== null)
    add(
      'collection_complete',
      'Samples',
      collection_complete ? 'Fully measured only' : 'Partly measured only',
      { collection_complete: null },
    );
  return found;
}
