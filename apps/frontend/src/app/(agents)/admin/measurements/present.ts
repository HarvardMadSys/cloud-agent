import type {
  MeasurementRecord,
  MeasurementSummary,
  MeasurementSummaryResponse,
} from '@/lib/api/adminMeasurements';

import { number } from '../shared';
import type { MeasurementSelection } from './selection';

/** The fewest eligible samples that make a percentile worth reading. */
export const MIN_PERCENTILE_SAMPLES = 20;

/** There is no browser-side producer, so no stored duration is the wait a user saw. */
export const SERVER_SIDE_NOTE =
  'Timed on the server. A sandbox startup runs from the runner claiming the turn to the prompt ' +
  'reaching the agent; a terminal or file request runs from the request being authorized to its ' +
  'result being ready. Network and browser time are not included, so none of these is the wait a ' +
  `user saw. With fewer than ${MIN_PERCENTILE_SAMPLES} counted samples a median or 95th ` +
  'percentile is only a rough figure.';

const PRODUCER_NAMES: Record<string, string> = {
  sandbox_manager: 'Sandbox Manager',
  'control-plane': 'Control plane',
  runner: 'Runner',
};

export function producerLabel(producer: string): string {
  return PRODUCER_NAMES[producer] ?? producer;
}

export interface FormattedDuration {
  display: string;
  /** The exact recorded microseconds: the display rounds, the record does not. */
  exact: string | null;
}

const ONE_DECIMAL = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 });
const NO_DECIMALS = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const TWO_DECIMALS = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

/** A missing value is `—`: a zero would be a claim the record never made. */
export function duration(us: number | null | undefined): FormattedDuration {
  if (typeof us !== 'number' || !Number.isFinite(us)) return { display: '—', exact: null };
  const exact = `${number(us)} µs`;
  const size = Math.abs(us);
  if (size < 1_000) return { display: exact, exact };
  // Each unit ends where its rounded number would reach the next one: 999.6 ms is 1.00 s.
  if (Math.round(size / 1_000) < 1_000) {
    const ms = (size < 10_000 ? ONE_DECIMAL : NO_DECIMALS).format(us / 1_000);
    return { display: `${ms} ms`, exact };
  }
  if (Math.round(size / 10_000) < 6_000) {
    const seconds = TWO_DECIMALS.format(us / 1_000_000);
    return { display: `${seconds} s`, exact };
  }
  const whole = Math.round(size / 1_000_000);
  const minutes = Math.floor(whole / 60);
  const seconds = whole % 60;
  return { display: `${us < 0 ? '-' : ''}${minutes} min ${seconds} s`, exact };
}

/** Of a length that is recorded in whole milliseconds: one that took less is 0 ms. */
export function milliseconds(ms: number | null | undefined): FormattedDuration {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return { display: '—', exact: null };
  const exact = `${number(ms)} ms`;
  return { display: ms < 1 ? exact : duration(ms * 1_000).display, exact };
}

/** Null when the whole is zero or unreported: a share of nothing is neither 0% nor 100%. */
export function shareOf(
  part: number | null | undefined,
  whole: number | null | undefined,
): string | null {
  if (typeof part !== 'number' || !Number.isFinite(part)) return null;
  if (typeof whole !== 'number' || !Number.isFinite(whole) || whole <= 0) return null;
  const percent = (part / whole) * 100;
  return `${ONE_DECIMAL.format(percent)}%`;
}

const OPERATION_NAMES: Record<string, string> = {
  'attempt.startup': 'Sandbox startup',
  'terminal.open': 'Terminal opening',
  'files.list': 'File listing',
  'files.open': 'File opening',
};

export const LISTED_OPERATIONS = Object.keys(OPERATION_NAMES);

const REQUEST_KIND_NAMES: Record<string, string> = {
  'terminal.list': 'list terminals',
  'terminal.create': 'create terminal',
  'terminal.stream_attach': 'attach stream',
  'files.read': 'read file',
};

/** Never folded together: a new sandbox and a reused live one are different operations. */
export const STARTUP_PATH_NAMES: Record<string, string> = {
  new_group: 'new sandbox',
  resume_stopped: 'stopped sandbox restarted',
  resume_running: 'running sandbox, agent restarted',
  reuse_live: 'live sandbox reused',
  unknown: 'path unclassified',
};

export function operationName(operation: string): string {
  return OPERATION_NAMES[operation] ?? operation;
}

/**
 * The coverage scope is added only when this page does not know it: a known one follows from the
 * operation, while an unknown one may cover something the server-side note does not.
 */
export function operationLabel(item: {
  operation: string;
  request_kind?: string | null;
  startup_path?: string | null;
  coverage_scope?: string | null;
}): string {
  const parts = [operationName(item.operation)];
  const kind = item.request_kind;
  if (kind && kind !== item.operation) parts.push(REQUEST_KIND_NAMES[kind] ?? kind);
  const path = item.startup_path;
  if (path) parts.push(STARTUP_PATH_NAMES[path] ?? path);
  const scope = item.coverage_scope;
  if (scope && !SCOPES[scope]) parts.push(coverageScope(scope).label);
  return parts.join(' · ');
}

export function stageName(name: string): string {
  const words = name
    .replace(/^sandbox_manager(?=[_.]|$)/, 'Sandbox Manager')
    .replace(/[_.]+/g, ' ')
    .trim();
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}` : name;
}

/** The outcomes the server counts as eligible for a distribution. */
const COMPLETE_OUTCOMES = new Set(['completed', 'dispatched']);

const OUTCOME_LABELS: Record<string, string> = {
  dispatched: 'Dispatched',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
  lease_lost: 'Lease lost',
  incomplete: 'Incomplete',
  superseded: 'Superseded',
  ok: 'OK',
  error: 'Error',
};

export function isCompleteOutcome(outcome: string): boolean {
  return COMPLETE_OUTCOMES.has(outcome);
}

export function outcomeLabel(outcome: string | null | undefined): string {
  if (!outcome) return 'Outcome not reported';
  return OUTCOME_LABELS[outcome] ?? `${outcome} (unrecognised outcome)`;
}

interface SampleResult {
  label: string;
  /** `ok` is quiet; the other two are the only results a reader has to act on. */
  tone: 'ok' | 'warn' | 'bad';
  title: string;
}

/**
 * An operation that failed and one that was not measured whole are said apart. A summary row
 * carries no truncation flag, so it can be called partial here but never whole.
 */
export function sampleResult(
  row: Pick<MeasurementSummary, 'outcome' | 'collection_complete'>,
): SampleResult {
  if (!isCompleteOutcome(row.outcome)) {
    return {
      label: outcomeLabel(row.outcome),
      tone: 'bad',
      title: 'The operation did not complete, so this sample is kept out of the timings.',
    };
  }
  if (!row.collection_complete) {
    return {
      label: 'Partly measured',
      tone: 'warn',
      title:
        'The operation completed, but not all of it was measured: the duration may be too short, ' +
        'so this sample is kept out of the timings.',
    };
  }
  return { label: 'Done', tone: 'ok', title: outcomeLabel(row.outcome) };
}

/** A call that another process was to time, which is recorded as `producer:call:stage`. */
function calledPart(fragment: string): { producer: string; call: string } {
  const [producer, id, ...stage] = fragment.split(':');
  if (!id) return { producer: fragment, call: '' };
  return { producer, call: stage.length ? `${stageName(stage.join(':'))} (${id})` : id };
}

/** The calls of each process, in words: "Sandbox Manager: Read (c1), List (c2)". */
function callsByProducer(fragments: string[]): Map<string, string[]> {
  const calls = new Map<string, string[]>();
  for (const { producer, call } of fragments.map(calledPart))
    calls.set(producer, [...(calls.get(producer) ?? []), ...(call ? [call] : [])]);
  return calls;
}

/**
 * "The operation failed" and "not all of it was measured" need different follow-ups, so they are
 * listed separately.
 */
export function partialReasons(record: MeasurementRecord): string[] {
  const reasons: string[] = [];
  if (!isCompleteOutcome(record.outcome)) {
    const at = record.failure_stage ? ` at the stage “${stageName(record.failure_stage)}”` : '';
    reasons.push(`The operation did not complete: ${outcomeLabel(record.outcome)}${at}.`);
  }
  if (!record.collection_complete)
    reasons.push('Not all of it was measured, so a time can be missing here or be too short.');
  const missing = callsByProducer(record.missing_fragments ?? []);
  for (const producer of record.missing_producers ?? [])
    if (!missing.has(producer)) missing.set(producer, []);
  for (const [producer, calls] of missing)
    reasons.push(
      `${producerLabel(producer)} sent no times${calls.length ? ` for ${calls.join(', ')}` : ''}.`,
    );
  const short = callsByProducer(record.truncated_fragments ?? []);
  for (const [producer, calls] of short)
    reasons.push(
      `${producerLabel(producer)} reached its time limit${calls.length ? ` in ${calls.join(', ')}` : ''}: what it timed took at least as long as is shown.`,
    );
  if (record.truncated && short.size === 0)
    reasons.push(
      'A time limit was reached: what was timed until then took at least as long as is shown.',
    );
  const dropped = record.dropped_spans;
  if (typeof dropped === 'number' && dropped > 0)
    reasons.push(
      `${number(dropped)} ${dropped === 1 ? 'step is' : 'steps are'} missing here: a sample keeps only so many.`,
    );
  return reasons;
}

interface CoverageLabel {
  label: string;
  basis: string;
}

const SCOPES: Record<string, CoverageLabel> = {
  server_request: {
    label: 'Server request',
    basis:
      'Timed by the control plane, once it knows who asks and which server has the sandbox, until ' +
      'the result is ready. Sending the answer and the work of the browser are not included.',
  },
  host_startup: {
    label: 'Host startup',
    basis:
      'Timed by the runner, from claiming the turn to handing the prompt to the agent. Waiting in ' +
      'the queue, the first words of the model and the browser are not included.',
  },
};

/** Invents no meaning for a scope this page does not know. */
export function coverageScope(scope: string | null | undefined): CoverageLabel {
  if (!scope) {
    return {
      label: 'Scope not reported',
      basis: 'This record does not say what its times cover.',
    };
  }
  const known = SCOPES[scope];
  if (known) return known;
  return {
    label: `${scope} (unknown scope)`,
    basis: 'This page does not know this scope, so it cannot say what the times cover.',
  };
}

export function coverageLine(scope: string | null | undefined): string {
  const { label, basis } = coverageScope(scope);
  return `${label}. ${basis}`;
}

export const ATTACHED_STAGE_NOTE =
  'Measured by another process and attached to the stage above. It has no position on this ' +
  'timeline and is not added to the total.';

export const TRUNCATED_STAGE_NOTE =
  'Measured only up to a time limit: the stage took at least this long.';

export const GAP_NAME = 'No stage recorded';

export const GAP_NOTE =
  'Part of the total, but no stage or span on this record covers this interval, so nothing ' +
  'says what happened in it.';

export interface TimelineRow {
  key: string;
  /**
   * `stage` and `span` sit on the record's own clock; `gap` is an interval of it nothing covers;
   * `attached` is another process's duration, with no position on this clock.
   */
  kind: 'stage' | 'span' | 'gap' | 'attached';
  depth: number;
  name: string;
  /** The recorded name, when the display name was made from it. */
  rawName: string | null;
  /** Offset on the record's timeline; null where the record gives none. */
  startUs: number | null;
  durationUs: number | null;
  /** Share of the record's total; null off the timeline. */
  share: string | null;
  /** The process that measured an attached duration. */
  source: string | null;
  /** An outcome worth showing: anything but success. */
  problem: string | null;
  /** How it stands, where that is neither success nor a problem. */
  standing?: string;
  /** A floor rather than a duration. */
  truncated: boolean;
  /** The operation itself, which holds all the others. */
  whole?: boolean;
}

function problemOutcome(outcome: string | null | undefined): string | null {
  if (!outcome || outcome === 'ok' || isCompleteOutcome(outcome)) return null;
  return outcomeLabel(outcome);
}

function overlaps(
  row: TimelineRow,
  startUs: number | null | undefined,
  durationUs: number | null | undefined,
): boolean {
  if (row.startUs === null || typeof startUs !== 'number') return false;
  const rowEnd = row.startUs + (row.durationUs ?? 0);
  const end = startUs + (typeof durationUs === 'number' ? durationUs : 0);
  return startUs < rowEnd && row.startUs < end;
}

/**
 * One record as a waterfall, in time order. An interval no stage or root span covers is a row of
 * its own, unless it is boundary noise. An attached child has no bar or share, because it is not on
 * this clock; a stage without an offset is listed last, without a bar.
 */
export function timelineRows(
  record: Pick<MeasurementRecord, 'stages' | 'spans' | 'duration_us'>,
): TimelineRow[] {
  const total = record.duration_us;
  interface Entry {
    row: TimelineRow;
    children: TimelineRow[];
  }
  const placed: Entry[] = [];
  const unplaced: Entry[] = [];

  (record.stages ?? []).forEach((stage, index) => {
    const start = typeof stage.start_offset_us === 'number' ? stage.start_offset_us : null;
    const entry: Entry = {
      row: {
        key: `stage-${index}`,
        kind: 'stage',
        depth: 0,
        name: stageName(stage.stage),
        rawName: stage.stage,
        startUs: start,
        durationUs: stage.duration_us,
        share: start === null ? null : shareOf(stage.duration_us, total),
        source: null,
        problem: null,
        truncated: false,
      },
      children: (stage.children ?? []).map((child, childIndex) => ({
        key: `stage-${index}-child-${childIndex}`,
        kind: 'attached' as const,
        depth: 1,
        name: stageName(child.stage),
        rawName: child.stage,
        startUs: null,
        durationUs: child.duration_us,
        share: null,
        source: child.source ?? null,
        problem: problemOutcome(child.outcome),
        truncated: Boolean(child.truncated),
      })),
    };
    (start === null ? unplaced : placed).push(entry);
  });

  const spans = record.spans ?? [];
  const spanIds = new Set(spans.map((span) => span.span_id));
  const spanEntries = new Map<string, Entry>();
  const spanRow = (span: (typeof spans)[number], depth: number): TimelineRow => ({
    key: `span-${span.span_id}`,
    kind: 'span',
    depth,
    name: stageName(span.name),
    rawName: span.name,
    startUs: span.start_offset_us,
    durationUs: typeof span.duration_us === 'number' ? span.duration_us : null,
    share: shareOf(span.duration_us, total),
    source: null,
    problem: problemOutcome(span.outcome),
    truncated: Boolean(span.truncated),
  });
  const hasChildren = new Set(spans.map((span) => span.parent_span_id).filter(Boolean));
  for (const span of spans) {
    // A child whose parent is not on this record is shown as a root rather than dropped.
    if (span.parent_span_id && spanIds.has(span.parent_span_id)) continue;
    // The runner records some steps (preflight) as both a stage and a span over the same interval.
    // One row says it; the span only adds a problem.
    const twin = placed.find(
      (entry) =>
        !hasChildren.has(span.span_id) &&
        entry.row.kind === 'stage' &&
        entry.row.rawName === span.name &&
        overlaps(entry.row, span.start_offset_us, span.duration_us),
    );
    if (twin) {
      twin.row.problem ??= problemOutcome(span.outcome);
      twin.row.truncated ||= Boolean(span.truncated);
      continue;
    }
    const entry: Entry = { row: spanRow(span, 0), children: [] };
    spanEntries.set(span.span_id, entry);
    placed.push(entry);
  }
  for (const span of spans) {
    if (!span.parent_span_id || !spanIds.has(span.parent_span_id)) continue;
    spanEntries.get(span.parent_span_id)?.children.push(spanRow(span, 1));
  }

  placed.sort((a, b) => (a.row.startUs ?? 0) - (b.row.startUs ?? 0));

  const rows: TimelineRow[] = [];
  const threshold = Math.max(1_000, (Number.isFinite(total) ? total : 0) * 0.01);
  let covered = 0;
  const gap = (from: number, to: number) => {
    if (to - from <= threshold) return;
    rows.push({
      key: `gap-${from}`,
      kind: 'gap',
      depth: 0,
      name: GAP_NAME,
      rawName: null,
      startUs: from,
      durationUs: to - from,
      share: shareOf(to - from, total),
      source: null,
      problem: null,
      truncated: false,
    });
  };
  for (const entry of placed) {
    const start = entry.row.startUs ?? 0;
    gap(covered, start);
    rows.push(entry.row, ...entry.children);
    covered = Math.max(covered, start + (entry.row.durationUs ?? 0));
  }
  if (placed.length && Number.isFinite(total)) gap(covered, total);
  for (const entry of unplaced) rows.push(entry.row, ...entry.children);
  return rows;
}

/** The boundaries a record was measured between, in words. */
export function measuredBetween(
  record: Pick<MeasurementRecord, 'coverage_scope' | 'start_boundary' | 'end_boundary'>,
): string | null {
  if (record.coverage_scope === 'host_startup') {
    return 'From the runner claiming the turn to the prompt reaching the agent';
  }
  if (record.coverage_scope === 'server_request') {
    return 'From the request being authorized to its result being ready';
  }
  if (record.start_boundary && record.end_boundary) {
    return `From ${record.start_boundary} to ${record.end_boundary}`;
  }
  return null;
}

type SampleGroup = Pick<MeasurementSelection, 'operation' | 'request_kind' | 'coverage_scope'>;

export interface TimingRow<Narrows = SampleGroup> {
  key: string;
  label: string;
  detail: string | null;
  title: string;
  /** Holds the list below to what the row is of, if it names that. */
  narrows: Narrows | null;
  samples: number;
  /** Those that the times leave out. `failed` when that is why, for all of them. */
  excluded: { label: string; title: string; failed: boolean } | null;
  min: FormattedDuration;
  p50: FormattedDuration;
  p95: FormattedDuration;
  max: FormattedDuration;
}

/** The label already says the first four, and the runtime version is said with the runtime. */
const LABELLED_DIMENSIONS = new Set([
  'operation',
  'request_kind',
  'startup_path',
  'coverage_scope',
  'runtime_version',
]);

function dimensionText(name: string, group: Record<string, string | number | null>): string {
  const value = group[name];
  if (name === 'runtime_id') {
    const version = group.runtime_version;
    if (value === null || value === undefined || value === '') return 'runtime not reported';
    return version ? `${value} ${version}` : String(value);
  }
  if (value === null || value === undefined || value === '') return `${name} not reported`;
  if (name === 'boundary_version') return `boundary v${value}`;
  if (name === 'execution_profile') return String(value);
  return `${name} ${value}`;
}

/** Only what the label says: a request named like its operation, and a known scope, go without. */
function narrowsTo(operation: string, dims: Record<string, string | number | null>) {
  const kind = String(dims.request_kind ?? '');
  const scope = String(dims.coverage_scope ?? '');
  return {
    operation: [operation],
    request_kind: kind && kind !== operation ? [kind] : [],
    coverage_scope: scope && !SCOPES[scope] ? [scope] : [],
  };
}

/**
 * One row per group the server compares. A dimension the label does not name is added only when it
 * differs between rows of the same operation. Percentiles cover only the eligible samples; the rest
 * are counted beside them.
 */
export function timingRows(response: MeasurementSummaryResponse): TimingRow[] {
  const seen = new Map<string, Map<string, Set<string>>>();
  for (const group of response.groups) {
    const dims = group.group ?? {};
    const operation = String(dims.operation ?? '');
    const values = seen.get(operation) ?? new Map<string, Set<string>>();
    seen.set(operation, values);
    for (const name of Object.keys(dims)) {
      if (LABELLED_DIMENSIONS.has(name)) continue;
      values.set(name, (values.get(name) ?? new Set<string>()).add(dimensionText(name, dims)));
    }
  }
  const varying = (operation: string) =>
    [...(seen.get(operation) ?? new Map<string, Set<string>>())]
      .filter(([, values]) => values.size > 1)
      .map(([name]) => name)
      .sort();

  // The server orders groups alphabetically; a reader expects the order things happen in.
  const rank = (names: Record<string, string>, value: unknown) => {
    const index = Object.keys(names).indexOf(String(value ?? ''));
    return index === -1 ? Number.MAX_SAFE_INTEGER : index;
  };
  const ordered = response.groups
    .map((group, index) => ({ group, index }))
    .sort(
      (a, b) =>
        rank(OPERATION_NAMES, a.group.group?.operation) -
          rank(OPERATION_NAMES, b.group.group?.operation) ||
        rank(REQUEST_KIND_NAMES, a.group.group?.request_kind) -
          rank(REQUEST_KIND_NAMES, b.group.group?.request_kind) ||
        rank(STARTUP_PATH_NAMES, a.group.group?.startup_path) -
          rank(STARTUP_PATH_NAMES, b.group.group?.startup_path),
    );

  return ordered.map(({ group, index }) => {
    const dims = group.group ?? {};
    const operation = String(dims.operation ?? '');
    const detail = varying(operation).map((name) => dimensionText(name, dims));
    const excludedCount = group.sample_count - group.eligible_count;
    const reasons: string[] = [];
    if (group.incomplete_count) {
      reasons.push(`${number(group.incomplete_count)} partly measured`);
    }
    if (group.failed_count) reasons.push(`${number(group.failed_count)} not successful`);
    // A sample that failed and was partly measured is in both counts, so they are not added up.
    const overlap = reasons.length > 1 ? '; one sample can be both' : '';
    const excludedTitle =
      `${reasons.join(', ')}. The timings use the ${number(group.eligible_count)} that ` +
      `completed and were measured whole${overlap}.`;
    // Say the one reason when there is one: "1 not counted" sends the reader to the tooltip.
    const failed = group.failed_count === excludedCount && !group.incomplete_count;
    const excludedLabel = failed
      ? `${number(excludedCount)} failed`
      : group.incomplete_count === excludedCount && !group.failed_count
        ? `${number(excludedCount)} incomplete`
        : `${number(excludedCount)} not counted`;
    return {
      key: `${index}:${Object.entries(dims)
        .map(([name, value]) => `${name}=${value}`)
        .join('|')}`,
      label: operationLabel({
        operation,
        request_kind: String(dims.request_kind ?? ''),
        startup_path: String(dims.startup_path ?? ''),
        coverage_scope: String(dims.coverage_scope ?? ''),
      }),
      detail: detail.length ? detail.join(' · ') : null,
      title: Object.entries(dims)
        .map(([name, value]) => `${name}=${value ?? 'not reported'}`)
        .join('\n'),
      narrows: operation ? narrowsTo(operation, dims) : null,
      samples: group.sample_count,
      excluded: excludedCount > 0 ? { label: excludedLabel, title: excludedTitle, failed } : null,
      min: duration(group.min_us),
      p50: duration(group.p50_us),
      p95: duration(group.p95_us),
      max: duration(group.max_us),
    };
  });
}
