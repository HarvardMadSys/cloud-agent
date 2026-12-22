// The overview's domain model: every step becomes a span on one of the four lanes, either one
// operation wide (`steps`) or where the records put it on the clock (`time`, see
// `trajectoryClock`). Nothing here invents a time, and a span is never dropped for lack of a
// timestamp.

import type { TrajectoryLane } from './trajectory';
import { recordsByAttempt, stepClock, type StepClock } from './trajectoryClock';
import type { StepKind, TrajectoryStep } from './trajectorySteps';

export type TimelineMode = 'steps' | 'time';

/** A closed interval in the active projection's domain. */
export interface DomainRange {
  start: number;
  end: number;
}

interface TimelineSpan extends DomainRange {
  key: string;
  /** The number the reader sees, which is scoped to the turn. */
  stepNo: number;
  turnNo: number;
  lane: TrajectoryLane;
  label: string;
  /** Set when `label` is a name the projection gave the step. */
  labelKey?: TrajectoryStep['labelKey'];
  kind: StepKind;
  isError: boolean;
  /** The recorded duration behind the span's width, when there is one. */
  durationMs: number | null;
  /** `time` only: the ends are receipt times of the records around the work. */
  approximate?: boolean;
  /** `time` only: the start or the end is not recorded, so the width is a floor. */
  floor?: boolean;
}

interface TimelineTurnBoundary {
  turnNo: number;
  at: number;
}

/** Where a compressed `time` projection took idle time out. */
interface TimelineBreak {
  /** The domain value the gap closed at. */
  at: number;
  /** How much recorded time the gap held. */
  removedMs: number;
}

export interface TimelineModel extends DomainRange {
  /** The projection the spans were derived with; `time` falls back to `steps`. */
  mode: TimelineMode;
  spans: TimelineSpan[];
  turns: TimelineTurnBoundary[];
  /** Narrowest window a reader may zoom to, in domain units. */
  minimumWindow: number;
  /** The gaps a compressed projection removed, in domain order. */
  breaks: TimelineBreak[];
}

const MINIMUM_ZOOM_OPERATIONS = 4;

const MINIMUM_ZOOM_MS = 20;

/**
 * The fewest operations the `steps` domain holds, so a run's first steps do not stretch across the
 * whole card.
 */
const MINIMUM_SEQUENCE_OPERATIONS = 10;

/** Idle time shorter than this stays drawn when gaps are compressed. */
const COMPRESSIBLE_GAP_MS = 1_000;

/** A cancelled call's error result only says that it was stopped. */
function isError(step: TrajectoryStep): boolean {
  return step.status !== 'cancelled' && (step.isError || step.status === 'failed');
}

function spanOf(step: TrajectoryStep, range: DomainRange, clock?: StepClock): TimelineSpan {
  return {
    key: step.key,
    stepNo: step.stepNo,
    turnNo: step.turnNo,
    lane: step.lane,
    label: step.label,
    labelKey: step.labelKey,
    kind: step.kind,
    isError: isError(step),
    durationMs: clock ? clock.durationMs : step.timing.durationMs,
    ...(clock?.approximate ? { approximate: true } : {}),
    ...(clock?.floor ? { floor: true } : {}),
    ...range,
  };
}

function sequenceModel(steps: TrajectoryStep[]): TimelineModel {
  const spans = steps.map((step, index) => spanOf(step, { start: index, end: index + 1 }));
  return {
    mode: 'steps',
    start: 0,
    end: Math.max(MINIMUM_SEQUENCE_OPERATIONS, spans.length),
    spans,
    turns: turnBoundaries(spans),
    minimumWindow: Math.min(MINIMUM_ZOOM_OPERATIONS, Math.max(1, spans.length)),
    breaks: [],
  };
}

/**
 * Take idle time out of spans on the recorded clock. Gaps are removed once, over the spans in time
 * order; each leaves a break.
 */
function compressGaps(raw: TimelineSpan[]): { spans: TimelineSpan[]; breaks: TimelineBreak[] } {
  const removedByKey = new Map<string, number>();
  const breaks: TimelineBreak[] = [];
  let removed = 0;
  let coveredUntil: number | null = null;
  for (const span of [...raw].sort(
    (left, right) => left.start - right.start || left.end - right.end,
  )) {
    const gap = coveredUntil === null ? 0 : span.start - coveredUntil;
    if (gap > COMPRESSIBLE_GAP_MS) {
      breaks.push({ at: span.start - removed - gap, removedMs: gap });
      removed += gap;
    }
    removedByKey.set(span.key, removed);
    coveredUntil = coveredUntil === null ? span.end : Math.max(coveredUntil, span.end);
  }
  const spans = raw.map((span) => {
    const offset = removedByKey.get(span.key) ?? 0;
    return { ...span, start: span.start - offset, end: span.end - offset };
  });
  return { spans, breaks };
}

/**
 * Project the run by recorded time: a call from its call record to its result, a model request
 * from the record it answered to its last output. `null` when no step carries any timing.
 */
function timedModel(steps: TrajectoryStep[], compress: boolean): TimelineModel | null {
  const records = recordsByAttempt(steps);
  let cursor: number | null = null;
  let timed = false;
  const raw: TimelineSpan[] = [];

  for (const step of steps) {
    const clock = stepClock(step, records);
    if (clock.start === null && clock.width === 0 && cursor === null) continue;
    const start = clock.start ?? cursor ?? 0;
    // A recorded start before the previous finish is kept: work that overlapped overlapped.
    if (clock.start !== null || step.timing.durationMs !== null) timed = true;
    raw.push(spanOf(step, { start, end: start + clock.width }, clock));
    cursor = Math.max(cursor ?? start, start + clock.width);
  }

  if (!timed || raw.length === 0) return null;

  const { spans, breaks } = compress ? compressGaps(raw) : { spans: raw, breaks: [] };
  const start = Math.min(...spans.map((span) => span.start));
  const end = Math.max(...spans.map((span) => span.end));
  return {
    mode: 'time',
    start,
    end: Math.max(end, start + 1),
    spans,
    turns: turnBoundaries(spans),
    minimumWindow: Math.min(MINIMUM_ZOOM_MS, Math.max(1, end - start)),
    breaks,
  };
}

function turnBoundaries(spans: TimelineSpan[]): TimelineTurnBoundary[] {
  const boundaries: TimelineTurnBoundary[] = [];
  const seen = new Set<number>();
  for (const span of spans) {
    if (seen.has(span.turnNo)) continue;
    seen.add(span.turnNo);
    boundaries.push({ turnNo: span.turnNo, at: span.start });
  }
  return boundaries;
}

/**
 * Project the run for the overview. `compress` takes idle gaps out of `time` and changes nothing
 * in `steps`.
 */
export function deriveTimeline(
  steps: TrajectoryStep[],
  mode: TimelineMode,
  compress = false,
): TimelineModel {
  if (mode === 'time') {
    const timed = timedModel(steps, compress);
    if (timed !== null) return timed;
  }
  return sequenceModel(steps);
}

/** Whether this run carries any timing a `time` projection could use. */
export function hasRecordedTiming(steps: TrajectoryStep[]): boolean {
  return steps.some(
    (step) =>
      (step.at !== null && Number.isFinite(Date.parse(step.at))) ||
      (step.timing.durationMs !== null && step.timing.durationMs > 0),
  );
}

/** The steps whose spans intersect an inclusive selection. */
export function focusKeys(model: TimelineModel, range: DomainRange): Set<string> {
  return new Set(
    model.spans
      .filter((span) => span.start <= range.end && span.end >= range.start)
      .map((span) => span.key),
  );
}

/** The span nearest a domain value, for a click that landed between marks. */
export function nearestSpan(model: TimelineModel, value: number): TimelineSpan | null {
  let nearest: TimelineSpan | null = null;
  let distance = Number.POSITIVE_INFINITY;
  for (const span of model.spans) {
    const gap = value < span.start ? span.start - value : value > span.end ? value - span.end : 0;
    if (gap < distance) {
      distance = gap;
      nearest = span;
    }
  }
  return nearest;
}
