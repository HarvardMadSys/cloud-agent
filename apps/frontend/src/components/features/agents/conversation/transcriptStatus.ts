import { lifecyclePhaseLabel } from '../adapt/events';
import { isActiveJobState } from '../conversationJob';
import { recordedSpan } from '../runState';
import type { AgentEvent, AgentJob } from '../types';

export type LifecycleEvent = Extract<AgentEvent, { kind: 'lifecycle' }>;

const SETUP_PHASES: ReadonlySet<string> = new Set([
  'started',
  'workspace_preparing',
  'checked_out',
  'workspace_reused',
  'workspace_created',
  'setup',
  'workspace_ready',
  'init',
]);

/**
 * The agent announcing itself, which its CLI can do again later in a turn, so a run of these alone
 * is not the sandbox's setup.
 */
export const AGENT_START: ReadonlySet<string> = new Set(['init']);

export const READY_PHASES: ReadonlySet<string> = new Set(['workspace_ready', 'init']);

/** Whether the milestone says that the sandbox was ready, as the end of its preparation does. */
export function isReady({ text, endedAt }: LifecycleEvent): boolean {
  return READY_PHASES.has(text) || (text === 'workspace_preparing' && Boolean(endedAt));
}

/** A stop or an interruption: a milestone crossed rather than ticked, and never folded away. */
export function lifecycleNeedsAttention(text: string): boolean {
  const phase = text.trim().toLowerCase();
  return phase === 'cancelled_by_owner' || phase.includes('superseded');
}

function isSetupPhase(event: AgentEvent | undefined): event is LifecycleEvent {
  return event?.kind === 'lifecycle' && SETUP_PHASES.has(event.text);
}

/** A milestone of a setup that never got ready, when no setup row stands for it. */
export function isUnfinishedSetupPhase(event: LifecycleEvent): boolean {
  return isSetupPhase(event) && !AGENT_START.has(event.text);
}

/** A stop, or a line that is no milestone, such as the error that ended the run. */
export function lifecycleStaysInView(event: LifecycleEvent): boolean {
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

export type SetupState = 'running' | 'ready';

/**
 * The run of setup milestones from `start` as one row, or null where the rows stay as they are: no
 * run starts there, it is only the agent announcing itself, or setup failed or was stopped and
 * reads step by step.
 */
export function setupRun(
  events: readonly AgentEvent[],
  start: number,
  live: boolean,
): { indices: number[]; state: SetupState } | null {
  const first = events[start];
  if (!isSetupPhase(first)) return null;
  const phases: LifecycleEvent[] = [];
  for (const event of events.slice(start)) {
    if (!isSetupPhase(event) || event.attemptNo !== first.attemptNo) break;
    phases.push(event);
  }
  if (phases.every(({ text }) => AGENT_START.has(text))) return null;
  const indices = phases.map((_phase, place) => start + place);
  if (phases.some(isReady)) return { indices, state: 'ready' };
  // Still setting up only while nothing has come after it.
  return live && start + phases.length === events.length ? { indices, state: 'running' } : null;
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
  const ready = phases.find(isReady);
  const workspace = recordedSpan(phases[0]?.at, ready?.endedAt ?? ready?.at);
  const container = Date.parse(phases[0]?.at ?? '') - (claimedAt ?? NaN);
  return workspace !== undefined && container >= 0
    ? { whole: container + workspace, container, workspace }
    : { workspace };
}
