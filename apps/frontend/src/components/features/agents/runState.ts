// Where a turn's run stands, read once for every place that says it: the task
// header's status pill and Stop, the status line in the transcript and above
// the message box, and the sidebar row's icon (`shownRun.ts`). Each used to
// read its own source, so at a run's end the transcript said the agent had
// finished while the turn's footer still said the run was in progress and
// Stop stayed.
//
// The turn's row says whether the run is queued, running or over, and only the
// row ends it. While it runs, its live attempt's records say how far it has got
// (`liveStage`, `liveNote`). An agent that has ended its turn leaves the run
// finishing, not done: the platform still saves the workspace and reports the
// end, and the row says how the run ended once it has. A turn that ended
// because its agent was not signed in waits for its owner's sign-in
// (`waitsForSignIn`).

import type { TranslationKey } from '@/lib/i18n/translate';
import type { AgentJob } from './types';

export type RunState =
  | 'queued'
  | 'settingUp'
  | 'starting'
  | 'awaitingFirst'
  | 'thinking'
  | 'runningTool'
  | 'finishing'
  | 'stopping'
  | 'done'
  | 'stopped'
  | 'signIn'
  | 'failed';

/**
 * What says whether a turn waits for its owner's sign-in. The failure cause is
 * the turn's own; the conversation's state is the whole conversation's.
 */
type SignInJob = Pick<AgentJob, 'state' | 'conversationState' | 'failureCause'>;

export type RunStateJob = Pick<AgentJob, 'cancelRequested' | 'liveNote' | 'liveStage'> & SignInJob;

/**
 * Whether a turn ended because its agent was not signed in to its owner's own
 * plan and is still the conversation's latest turn: `latest` says no later
 * turn is known, and the conversation's state says none has started since.
 * The agent waits for that sign-in, which is the owner's next step, and the
 * turn's card offers it (`useSignInAgain`). An earlier turn that failed this
 * way waits for nothing once a later one exists, even when that one failed
 * too. The header's pill and the sidebar row's icon both read it here.
 */
export function waitsForSignIn(job: SignInJob, latest: boolean): boolean {
  return (
    latest &&
    job.state === 'failed' &&
    job.conversationState === 'failed' &&
    job.failureCause === 'subscription_sign_in_required'
  );
}

/** How far a running turn has got, from its live attempt's records. */
function runningState({ liveNote, liveStage }: RunStateJob): RunState {
  if (liveStage === 'settled') return 'finishing';
  if (liveNote === 'Starting agent') return 'starting';
  if (liveNote === 'Waiting for first response') return 'awaitingFirst';
  if (liveNote === 'Running tool call') return 'runningTool';
  if (liveNote !== undefined || liveStage === 'agent') return 'thinking';
  return 'settingUp';
}

/** What the page knows of a turn beside its row. */
export interface RunStateContext {
  /** No later turn of the conversation is known (`waitsForSignIn`). */
  latest: boolean;
  /**
   * The page's own Stop request, which the row records as `cancelRequested`
   * once the server has it.
   */
  stopping?: boolean;
}

/** The run's state. */
export function runState(
  job: RunStateJob,
  { latest, stopping = false }: RunStateContext,
): RunState {
  if (job.state === 'done' || job.state === 'needs_review') return 'done';
  if (job.state === 'cancelled') return 'stopped';
  if (job.state === 'failed') return waitsForSignIn(job, latest) ? 'signIn' : 'failed';
  if (stopping || job.cancelRequested) return 'stopping';
  if (job.state === 'queued') return 'queued';
  return runningState(job);
}

const ENDED: ReadonlySet<RunState> = new Set(['done', 'stopped', 'signIn', 'failed']);

/** Whether the run has not ended yet: Stop applies, and its time still counts. */
export function isLiveRunState(state: RunState): boolean {
  return !ENDED.has(state);
}

/** What the header's status pill calls each state. */
export const RUN_STATE_LABELS: Record<RunState, TranslationKey> = {
  queued: 'runState.queued',
  settingUp: 'runState.settingUp',
  starting: 'runState.starting',
  awaitingFirst: 'runState.awaitingFirst',
  thinking: 'runState.thinking',
  runningTool: 'runState.runningTool',
  finishing: 'runState.finishing',
  stopping: 'runState.stopping',
  done: 'runState.done',
  stopped: 'runState.stopped',
  // The sidebar's words for it, so the two say it alike.
  signIn: 'conversation.state.signIn',
  failed: 'runState.failed',
};

/** Whole seconds, as the status pill shows them: "45s", "3m 5s", "1h 2m". */
export function runClock(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(seconds / 60);
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  return minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

/** Milliseconds between two recorded times, when both parse and run forwards. */
function span(from?: string | null, to?: string | null): number | undefined {
  const start = Date.parse(from ?? '');
  const end = Date.parse(to ?? '');
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : undefined;
}

export type RunTimeJob = Pick<AgentJob, 'createdAt' | 'startedAt' | 'finishedAt' | 'durationMs'>;

/**
 * How long the run has taken, in milliseconds, or undefined when the row does
 * not say. A queued run counts from when it was sent, a live one from when it
 * started (or from `observedAt`, when the page first saw it, if the row has no
 * start), and an ended one from its start to its end.
 */
export function runElapsed(
  job: RunTimeJob,
  state: RunState,
  now: number,
  observedAt: number,
): number | undefined {
  if (!isLiveRunState(state)) return span(job.startedAt, job.finishedAt) ?? job.durationMs;
  const from = Date.parse((state === 'queued' ? job.createdAt : job.startedAt) ?? '');
  return Math.max(0, now - (Number.isFinite(from) ? from : observedAt));
}
