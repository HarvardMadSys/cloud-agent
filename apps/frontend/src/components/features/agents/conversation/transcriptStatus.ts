// Which transcript rows Chat draws as one status that changes in place: the
// milestones of getting a sandbox ready, and the diagnostics only the Detailed
// view lists. A model's retries are folded into one row earlier, when the log
// is read (`TranscriptFold`).

import type { AgentEvent, AgentJob } from '../types';
import type { TranscriptPresentation } from './transcriptPresentation';

export type LifecycleEvent = Extract<AgentEvent, { kind: 'lifecycle' }>;

/** The milestones of getting a sandbox ready for the agent. */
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
 * The agent announcing itself. Its CLI can do so again later in a turn, where
 * it is not the sandbox's setup, so a run of these alone stays as it was.
 */
const AGENT_START: ReadonlySet<string> = new Set(['init', 'system']);

/** The milestones after which the sandbox is ready for the agent. */
const READY_PHASES: ReadonlySet<string> = new Set(['workspace_ready', 'init', 'system']);

/** A stop or an interruption: a milestone crossed rather than ticked, and never folded away. */
export function lifecycleNeedsAttention(text: string): boolean {
  const phase = text.trim().toLowerCase();
  return phase === 'cancelled_by_owner' || phase.includes('superseded');
}

function isSetupPhase(event: AgentEvent | undefined): event is LifecycleEvent {
  return event?.kind === 'lifecycle' && !event.diagnostic && SETUP_PHASES.has(event.text);
}

/** Whether a transcript is the running turn's live attempt, whose newest status is current. */
export function isLiveTranscript(
  job: Pick<AgentJob, 'state'>,
  selectedAttemptIsCurrent: boolean,
): boolean {
  return job.state === 'running' && selectedAttemptIsCurrent;
}

/** The agent's closing record, which reads "Agent finished". */
function isAgentEnd(event: AgentEvent): boolean {
  return event.kind === 'lifecycle' && !event.diagnostic && event.text === 'result';
}

/**
 * Rows Chat does not draw outside the Detailed view, which lists every record:
 * diagnostics, and in a live transcript the agent's closing record. The run has
 * not ended while the platform still saves its workspace, so the status line
 * says it is finishing (`runState`), and "Agent finished" shows once the run
 * has ended.
 */
export function hiddenRows(
  events: readonly AgentEvent[],
  presentation?: TranscriptPresentation,
  live = false,
): number[] {
  if (presentation === 'detailed') return [];
  return events.flatMap((event, index) =>
    (live && isAgentEnd(event)) || (event.kind === 'lifecycle' && event.diagnostic) ? [index] : [],
  );
}

/**
 * Whether a live transcript ends by saying what the agent is doing. Not while
 * its last row is a model request being retried, or the sandbox's setup row
 * while the sandbox is being set up: that row already says what the run is
 * waiting for.
 */
export function showsLiveStatus(
  live: boolean,
  events: readonly AgentEvent[],
  presentation?: TranscriptPresentation,
): boolean {
  if (!live) return false;
  const hidden = new Set(hiddenRows(events, presentation, live));
  const last = lastDrawnRow(events, hidden);
  return events[last]?.kind !== 'model_retry' && !endsSettingUp(events, hidden, presentation);
}

/** Whether a live transcript's last row is its sandbox's setup row, still running. */
function endsSettingUp(
  events: readonly AgentEvent[],
  hidden: ReadonlySet<number>,
  presentation?: TranscriptPresentation,
): boolean {
  // The Detailed view lists each setup phase, with nothing still running.
  if (presentation === 'detailed') return false;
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

/** The index of the last row Chat draws, or -1. */
export function lastDrawnRow(events: readonly AgentEvent[], hidden: ReadonlySet<number>): number {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    if (!hidden.has(index)) return index;
  }
  return -1;
}

/** How far a sandbox's setup has got, as its one row says. */
export type SetupState = 'running' | 'ready';

/**
 * The run of setup milestones that starts at `start`, as one row's indices
 * and state, or null where the rows stay as they are: no run starts there, it
 * is only the agent announcing itself, or the sandbox never got ready and is
 * no longer getting there (a failure or a stop then reads step by step).
 *
 * `live` says the turn is running and showing its live attempt.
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

/** Milliseconds between two recorded times, when both parse and run forwards. */
function recordedSpan(from?: string | null, to?: string | null): number | undefined {
  const start = Date.parse(from ?? '');
  const end = Date.parse(to ?? '');
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : undefined;
}

/** How long the sandbox took to get ready, from its first milestone to the first ready one. */
export function setupDuration(phases: readonly LifecycleEvent[]): number | undefined {
  const ready = phases.find((phase) => READY_PHASES.has(phase.text));
  return recordedSpan(phases[0]?.at, ready?.at);
}
