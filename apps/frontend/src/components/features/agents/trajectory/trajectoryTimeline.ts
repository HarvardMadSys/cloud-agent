// The overview's domain model.
//
// The step list is an order; the overview is a picture of that order. This
// module is the projection between the two: every step becomes a span on one of
// the four lanes, either one operation wide (`steps`) or where the platform's
// records put it on the clock (`time`, see `trajectoryClock`), plus the turn
// boundaries a reader navigates by.
//
// Two rules shape it. Nothing here invents a time: a step the platform did not
// time keeps its place in the order and says so through `timed`. And a span is
// never dropped for lack of a timestamp — a projection that silently loses rows
// is worse than one that draws a marker.

import type { TrajectoryLane } from './trajectory';
import { recordsByAttempt, stepClock, type StepClock } from './trajectoryClock';
import type { StepKind, StepStatus, TrajectoryStep } from './trajectorySteps';

/** How the overview projects a step onto the track. */
export type TimelineMode = 'steps' | 'time';

/** A closed interval in the active projection's domain. */
export interface DomainRange {
  start: number;
  end: number;
}

/** One step, projected into the active domain. */
interface TimelineSpan extends DomainRange {
  /** The step's stable key; selection is by this, never by position. */
  key: string;
  /** Position in the step list, for ordering the ledger's focus. */
  index: number;
  /** The number the reader sees, which is scoped to the turn. */
  stepNo: number;
  turnNo: number;
  lane: TrajectoryLane;
  label: string;
  /** Set when `label` is a name the projection gave the step, as on the step. */
  labelKey?: TrajectoryStep['labelKey'];
  kind: StepKind;
  status: StepStatus;
  isError: boolean;
  /** The recorded duration behind the span's width, when there is one. */
  durationMs: number | null;
  /** Whether the width came from a recorded duration rather than the order. */
  timed: boolean;
  /** `time` only: the ends are receipt times of the records around the work (≈). */
  approximate?: boolean;
  /** `time` only: the start or the end is not recorded, so the width is a floor (≥). */
  floor?: boolean;
}

/** Where a turn starts in the active domain. */
interface TimelineTurnBoundary {
  turnNo: number;
  at: number;
}

/** Where a compressed `time` projection took idle time out. */
export interface TimelineBreak {
  /** The domain value the gap closed at. */
  at: number;
  /** How much recorded time the gap held. */
  removedMs: number;
}

/** The whole run, projected. */
export interface TimelineModel extends DomainRange {
  /** The projection the spans were derived with; `time` falls back to `steps`. */
  mode: TimelineMode;
  spans: TimelineSpan[];
  turns: TimelineTurnBoundary[];
  /** Narrowest window a reader may zoom to, in domain units. */
  minimumWindow: number;
  /** Whether any span carries recorded time. */
  timed: boolean;
  /** Whether idle time was taken out of a `time` projection. */
  compressed: boolean;
  /** The gaps a compressed projection removed, in domain order; empty otherwise. */
  breaks: TimelineBreak[];
}

/**
 * Operations a reader may zoom to in `steps`, mirroring the desktop harness:
 * four operations across the card is as far in as the picture stays useful.
 */
const MINIMUM_ZOOM_OPERATIONS = 4;

/** Recorded milliseconds a reader may zoom to in `time`, mirroring the harness. */
const MINIMUM_ZOOM_MS = 20;

/**
 * The fewest operations the `steps` domain holds. A run's first steps then
 * take their share of the card from the left, rather than one user message
 * stretching across all of it.
 */
const MINIMUM_SEQUENCE_OPERATIONS = 10;

/**
 * Idle time shorter than this stays drawn when gaps are compressed: taking it
 * out would add a break marker for less than a second.
 */
const COMPRESSIBLE_GAP_MS = 1_000;

/** A step drawn as an error. A cancelled call's error result only says that it was stopped. */
function isError(step: TrajectoryStep): boolean {
  return step.status !== 'cancelled' && (step.isError || step.status === 'failed');
}

function spanOf(
  step: TrajectoryStep,
  index: number,
  range: DomainRange,
  timed: boolean,
  clock?: StepClock,
): TimelineSpan {
  return {
    key: step.key,
    index,
    stepNo: step.stepNo,
    turnNo: step.turnNo,
    lane: step.lane,
    label: step.label,
    labelKey: step.labelKey,
    kind: step.kind,
    status: step.status,
    isError: isError(step),
    durationMs: clock ? clock.durationMs : step.timing.durationMs,
    timed,
    ...(clock?.approximate ? { approximate: true } : {}),
    ...(clock?.floor ? { floor: true } : {}),
    ...range,
  };
}

function sequenceModel(steps: TrajectoryStep[]): TimelineModel {
  const spans = steps.map((step, index) =>
    spanOf(step, index, { start: index, end: index + 1 }, false),
  );
  const turns = turnBoundaries(spans);
  return {
    mode: 'steps',
    start: 0,
    end: Math.max(MINIMUM_SEQUENCE_OPERATIONS, spans.length),
    spans,
    turns,
    minimumWindow: Math.min(MINIMUM_ZOOM_OPERATIONS, Math.max(1, spans.length)),
    timed: false,
    compressed: false,
    breaks: [],
  };
}

/**
 * Take idle time out of spans on the recorded clock.
 *
 * Gaps are removed once, over the spans in time order, so a span keeps the
 * offset of every gap that closed before it, and each removed gap leaves a
 * break where it was.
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
 * Project the run by recorded time, on the clock the records give.
 *
 * Each step sits where `stepClock` puts it: a call from its call record to its
 * result, a model request from the record it answered to its last output. The
 * time between is drawn as it passed unless the reader asks for idle gaps to
 * be compressed, since an agent that waited twenty minutes on a human would
 * otherwise flatten every span in the run to nothing. Returns `null` when no
 * step carries any timing, so the caller can fall back to the order rather
 * than drawing a flat line.
 */
function timedModel(steps: TrajectoryStep[], compress: boolean): TimelineModel | null {
  const records = recordsByAttempt(steps);
  let cursor: number | null = null;
  let timed = false;
  const raw: TimelineSpan[] = [];

  steps.forEach((step, index) => {
    const clock = stepClock(step, records);
    if (clock.start === null && clock.width === 0 && cursor === null) return;
    const start = clock.start ?? cursor ?? 0;
    // A recorded start before the previous finish is not overwritten: work that
    // overlapped overlapped, and the lanes can show it.
    if (clock.start !== null || step.timing.durationMs !== null) timed = true;
    raw.push(spanOf(step, index, { start, end: start + clock.width }, clock.width > 0, clock));
    cursor = Math.max(cursor ?? start, start + clock.width);
  });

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
    timed: true,
    compressed: compress,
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
 * Project the run for the overview.
 *
 * `time` falls back to `steps` when the platform recorded no timing at all, so
 * the toggle can never produce an empty picture. `compress` takes idle gaps
 * out of `time` and changes nothing in `steps`.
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
