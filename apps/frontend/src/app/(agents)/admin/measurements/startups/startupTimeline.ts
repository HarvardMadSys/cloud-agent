import type { AdminAttemptTrajectory } from '@/lib/api/adminRuns';
import type { Span } from '@/lib/api/agents/spans';

import { GAP_NAME, type TimelineRow } from '../present';
import { callsSandboxManager, startupStageName, STATE_NAMES } from './startupNames';

const MS = 1_000;
/** The share of a startup from which an interval without a stage is worth a row. */
const GAP_SHARE = 0.01;

/** Where a stage lies in its startup, in milliseconds. */
interface Placed {
  stage: Span;
  start: number | null;
  end: number | null;
}

/** Whether a stage never ended: it is still open in a run that is no longer running. */
export function isCutOff(state: Span['state'], runStatus: string): boolean {
  return state === 'open' && runStatus !== 'running';
}

type Stages = Pick<AdminAttemptTrajectory, 'spans' | 'status'>;

const isStartup = ({ kind, name }: Span) => kind === 'stage' && name === 'startup';

/** Whether the startup had not ended when the stages of its run were read. */
export const isUnderWay = (run: Stages | null) =>
  run?.status === 'running' && run.spans.some((span) => isStartup(span) && span.state === 'open');

/** One that failed or never ended is a problem; one that is under way or was stopped is not. */
function standingOf(
  state: Span['state'],
  runStatus: string,
): Pick<TimelineRow, 'problem' | 'standing'> {
  if (state === 'done') return { problem: null };
  if (isCutOff(state, runStatus)) return { problem: STATE_NAMES.lost };
  const word = STATE_NAMES[state];
  return state === 'failed' ? { problem: word } : { problem: null, standing: word };
}

function rowOf(
  { stage, start }: Placed,
  runStatus: string,
  { depth, source }: Pick<TimelineRow, 'depth' | 'source'> = { depth: 0, source: null },
): TimelineRow {
  return {
    key: `stage-${stage.no}`,
    kind: 'stage',
    depth,
    name: startupStageName(stage.name),
    rawName: stage.name,
    startUs: start === null ? null : start * MS,
    durationUs: stage.duration_ms === null ? null : stage.duration_ms * MS,
    share: null,
    source,
    ...standingOf(stage.state, runStatus),
    truncated: false,
  };
}

function gapRow(from: number, to: number): TimelineRow {
  return {
    key: `gap-${from}`,
    kind: 'gap',
    depth: 0,
    name: GAP_NAME,
    rawName: null,
    startUs: from * MS,
    durationUs: (to - from) * MS,
    share: null,
    source: null,
    problem: null,
    truncated: false,
  };
}

/**
 * One startup, then its stages in the order they began, each at its own place on one scale, so that
 * those that ran at the same time are seen to. What ran inside a stage comes after it, one step in.
 * An interval of the startup that no stage covers is a row too. One of unknown beginning has no
 * place and comes last. Null without a startup.
 */
export function startupTimeline({ spans, status }: Stages): {
  rows: TimelineRow[];
  totalUs: number;
} | null {
  const stages = spans.filter(({ kind }) => kind === 'stage');
  const startup = stages.find(isStartup);
  if (!startup) return null;

  const begins = stages.flatMap(({ started_at }) => (started_at ? [Date.parse(started_at)] : []));
  const began = startup.started_at ? Date.parse(startup.started_at) : Math.min(...begins);
  const placed = (stage: Span): Placed => {
    const start = stage.started_at ? Date.parse(stage.started_at) - began : null;
    const { duration_ms: length } = stage;
    return { stage, start, end: start === null || length === null ? null : start + length };
  };
  const inside = new Map<number, Placed[]>();
  const known = new Set(stages.map(({ no }) => no));
  for (const stage of stages) {
    if (stage === startup) continue;
    // One inside a stage that was not kept is shown as the startup's own.
    const parent = known.has(stage.parent) ? stage.parent : startup.no;
    inside.set(parent, [...(inside.get(parent) ?? []), placed(stage)]);
  }
  const byStart = (a: Placed, b: Placed) =>
    (a.start ?? Infinity) - (b.start ?? Infinity) || a.stage.no - b.stage.no;
  const inOrder = (no: number) => [...(inside.get(no) ?? [])].sort(byStart);

  // A startup that has not ended is drawn as long as what is known of it.
  const ends = stages.flatMap((stage) => placed(stage).end ?? []);
  const total = startup.duration_ms ?? Math.max(0, ...ends);

  const rows: TimelineRow[] = [];
  const add = (one: Placed, depth: number, source: string | null) => {
    rows.push(rowOf(one, status, { depth, source }));
    const by = callsSandboxManager(one.stage.name) ? 'sandbox_manager' : source;
    for (const child of inOrder(one.stage.no)) add(child, depth + 1, by);
  };
  const whole = rowOf({ stage: startup, start: 0, end: total }, status);
  let covered = 0;
  const gap = (to: number) => {
    if (to - covered > Math.max(1, total * GAP_SHARE)) rows.push(gapRow(covered, to));
  };
  for (const one of inOrder(startup.no)) {
    if (one.start !== null) gap(one.start);
    add(one, 0, null);
    // After one of unknown length nobody can say what is not covered.
    if (one.start !== null) covered = Math.max(covered, one.end ?? Infinity);
  }
  if (rows.length > 0 && startup.duration_ms !== null) gap(total);
  return { rows: [{ ...whole, whole: true }, ...rows], totalUs: total * MS };
}
