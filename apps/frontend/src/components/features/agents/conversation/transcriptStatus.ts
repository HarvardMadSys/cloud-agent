import { lifecyclePhaseLabel } from '../adapt/events';
import { isActiveJobState } from '../conversationJob';
import type { AgentEvent, AgentJob } from '../types';

export type LifecycleEvent = Extract<AgentEvent, { kind: 'lifecycle' }>;

const SETUP_PHASES: ReadonlySet<string> = new Set([
  'started',
  'workspace_preparing',
  'checked_out',
  'workspace_reused',
  'workspace_created',
  'context_restored',
  'setup',
  'workspace_ready',
  'init',
  'system',
]);

/**
 * The agent announcing itself, which its CLI can do again later in a turn, so a run of these alone
 * is not the sandbox's setup.
 */
const AGENT_START: ReadonlySet<string> = new Set(['init', 'system']);

const READY_PHASES: ReadonlySet<string> = new Set(['workspace_ready', 'init', 'system']);

/** A stop or an interruption: a milestone crossed rather than ticked, and never folded away. */
export function lifecycleNeedsAttention(text: string): boolean {
  const phase = text.trim().toLowerCase();
  return phase === 'cancelled_by_owner' || phase.includes('superseded');
}

function isSetupPhase(event: AgentEvent | undefined): event is LifecycleEvent {
  return event?.kind === 'lifecycle' && !event.diagnostic && SETUP_PHASES.has(event.text);
}

/** A milestone of a setup that never got ready, when no setup row stands for it. */
export function isUnfinishedSetupPhase(event: LifecycleEvent): boolean {
  return isSetupPhase(event) && !AGENT_START.has(event.text);
}

/** A stop, or a line that is no milestone, such as the error that ended the run. */
export function lifecycleStaysInView(event: LifecycleEvent): boolean {
  if (event.diagnostic) return false;
  return lifecycleNeedsAttention(event.text) || !lifecyclePhaseLabel(event.text).milestone;
}

export function isLiveTranscript(
  job: Pick<AgentJob, 'state'>,
  selectedAttemptIsCurrent: boolean,
): boolean {
  return job.state === 'running' && selectedAttemptIsCurrent;
}

/** Whether the shown attempt is over. An earlier one is, even while the turn runs again. */
export function hasEndedTranscript(
  job: Pick<AgentJob, 'state'>,
  selectedAttemptIsCurrent: boolean,
): boolean {
  return !(selectedAttemptIsCurrent && isActiveJobState(job.state));
}

/** The agent's closing record. */
function isAgentEnd(event: AgentEvent): boolean {
  return event.kind === 'lifecycle' && !event.diagnostic && event.text === 'result';
}

/**
 * Rows Chat leaves to the Trajectory: diagnostics, and the agent's closing record, since the run's
 * status already says whether it is finishing or done.
 */
export function hiddenRows(events: readonly AgentEvent[]): number[] {
  return events.flatMap((event, index) =>
    isAgentEnd(event) || (event.kind === 'lifecycle' && event.diagnostic) ? [index] : [],
  );
}

/**
 * Whether a live transcript ends by saying what the agent is doing. Not when its last row, a
 * retried request or a running setup, already says what the run is waiting for.
 */
export function showsLiveStatus(live: boolean, events: readonly AgentEvent[]): boolean {
  if (!live) return false;
  const hidden = new Set(hiddenRows(events));
  const last = lastDrawnRow(events, hidden);
  return events[last]?.kind !== 'model_retry' && !endsSettingUp(events, hidden);
}

function endsSettingUp(events: readonly AgentEvent[], hidden: ReadonlySet<number>): boolean {
  const last = lastDrawnRow(events, hidden);
  const lastRow = events[last];
  if (!isSetupPhase(lastRow)) return false;
  let start = last;
  for (let index = last - 1; index >= 0; index -= 1) {
    if (hidden.has(index)) continue;
    if (!isSetupPhase(events[index]) || events[index].attemptNo !== lastRow.attemptNo) break;
    start = index;
  }
  return setupRun(events, start, hidden, true)?.state === 'running';
}

export function lastDrawnRow(events: readonly AgentEvent[], hidden: ReadonlySet<number>): number {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    if (!hidden.has(index)) return index;
  }
  return -1;
}

export type SetupState = 'running' | 'ready';

/**
 * The run of setup milestones from `start` as one row, or null where the rows stay as they are: no
 * run starts there, it is only the agent announcing itself, or setup failed or was stopped and
 * reads step by step.
 */
export function setupRun(
  events: readonly AgentEvent[],
  start: number,
  skipped: ReadonlySet<number>,
  live: boolean,
): { indices: number[]; state: SetupState } | null {
  const first = events[start];
  if (!isSetupPhase(first)) return null;
  const indices: number[] = [];
  let end = start;
  for (; end < events.length; end += 1) {
    if (skipped.has(end)) continue;
    const event = events[end];
    if (!isSetupPhase(event) || event.attemptNo !== first.attemptNo) break;
    indices.push(end);
  }
  const phases = indices.map((index) => (events[index] as LifecycleEvent).text);
  if (phases.every((phase) => AGENT_START.has(phase))) return null;
  if (phases.some((phase) => READY_PHASES.has(phase))) return { indices, state: 'ready' };
  // Still setting up only while nothing has come after it.
  return live && lastDrawnRow(events, skipped) < end ? { indices, state: 'running' } : null;
}

function recordedSpan(from?: string | null, to?: string | null): number | undefined {
  const start = Date.parse(from ?? '');
  const end = Date.parse(to ?? '');
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : undefined;
}

/** How long a sandbox took to be ready, in ms, with its two parts. */
export interface SetupSpans {
  /** From the host claiming the turn until the sandbox was ready. */
  whole?: number;
  /** Until the container ran, which its first milestone records. */
  container?: number;
  /** From there, preparing the workspace. */
  workspace?: number;
}

export function setupSpans(
  phases: readonly LifecycleEvent[],
  claimedAt: number | null | undefined,
): SetupSpans {
  const ready = phases.find((phase) => READY_PHASES.has(phase.text));
  const workspace = recordedSpan(phases[0]?.at, ready?.at);
  if (claimedAt == null || workspace === undefined) return { workspace };
  const container = Date.parse(phases[0].at ?? '') - claimedAt;
  return { whole: container + workspace, container, workspace };
}
