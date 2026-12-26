// Where a turn's run stands, read once for the header's status pill and Stop, the status line and
// the sidebar row's icon. Only the turn's row says it is queued, running or over; while it runs,
// its live attempt says how far it has got. An agent that ended its turn leaves the run `finishing`
// until the platform has saved the workspace.

import type { TranslationKey } from '@/lib/i18n/translate';
import type { AgentJob } from './types';

export type RunState =
  | 'queued'
  | 'settingUp'
  | 'signInWait'
  | 'starting'
  | 'awaitingFirst'
  | 'thinking'
  | 'runningTool'
  | 'answerWait'
  | 'finishing'
  | 'stopping'
  | 'done'
  | 'stopped'
  | 'signIn'
  | 'failed';

type SignInJob = Pick<AgentJob, 'state' | 'conversationState' | 'failureCause' | 'signInWait'>;

export type RunStateJob = Pick<AgentJob, 'cancelRequested' | 'liveNote' | 'liveStage'> & SignInJob;

/** Whether a turn is running and waits for its owner to sign in to its agent's own plan. */
export function runWaitsForSignIn(job: Pick<AgentJob, 'state' | 'signInWait'>): boolean {
  return job.state === 'running' && job.signInWait === true;
}

/**
 * Whether a turn ended because its agent was not signed in to its owner's own plan and is still
 * the conversation's latest turn (`latest`: no later turn is known). An earlier turn that failed
 * this way waits for nothing.
 */
export function waitsForSignIn(job: SignInJob, latest: boolean): boolean {
  return (
    latest &&
    job.state === 'failed' &&
    job.conversationState === 'failed' &&
    job.failureCause === 'subscription_sign_in_required'
  );
}

function runningState({ liveNote, liveStage }: RunStateJob, asking: boolean): RunState {
  if (liveStage === 'settled') return 'finishing';
  if (asking) return 'answerWait';
  if (liveNote === 'Starting agent') return 'starting';
  if (liveNote === 'Waiting for first response') return 'awaitingFirst';
  if (liveNote === 'Running tool call') return 'runningTool';
  if (liveNote !== undefined || liveStage === 'agent') return 'thinking';
  return 'settingUp';
}

interface RunStateContext {
  /** No later turn of the conversation is known. */
  latest: boolean;
  /** The page's own Stop request, before the row records it. */
  stopping?: boolean;
  /** The agent waits for the owner's answer to a question (`useSessionReview`). */
  asking?: boolean;
}

export function runState(
  job: RunStateJob,
  { latest, stopping = false, asking = false }: RunStateContext,
): RunState {
  if (job.state === 'done' || job.state === 'needs_review') return 'done';
  if (job.state === 'cancelled') return 'stopped';
  if (job.state === 'failed') return waitsForSignIn(job, latest) ? 'signIn' : 'failed';
  if (stopping || job.cancelRequested) return 'stopping';
  if (job.state === 'queued') return 'queued';
  return runWaitsForSignIn(job) ? 'signInWait' : runningState(job, asking);
}

const ENDED: ReadonlySet<RunState> = new Set(['done', 'stopped', 'signIn', 'failed']);

export function isLiveRunState(state: RunState): boolean {
  return !ENDED.has(state);
}

export const RUN_STATE_LABELS: Record<RunState, TranslationKey> = {
  queued: 'runState.queued',
  settingUp: 'runState.settingUp',
  // The sidebar's words, so the two say it alike.
  signInWait: 'conversation.state.signIn',
  starting: 'runState.starting',
  awaitingFirst: 'runState.awaitingFirst',
  thinking: 'runState.thinking',
  runningTool: 'runState.runningTool',
  answerWait: 'sidebar.needsReview',
  finishing: 'runState.finishing',
  stopping: 'runState.stopping',
  done: 'runState.done',
  stopped: 'runState.stopped',
  signIn: 'conversation.state.signIn',
  failed: 'runState.failed',
};

/** Whole seconds: "45s", "3m 5s", "1h 2m". */
export function runClock(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(seconds / 60);
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  return minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

/** The ms between two recorded times, when both parse and the second is not before the first. */
export function recordedSpan(from?: string | null, to?: string | null): number | undefined {
  const start = Date.parse(from ?? '');
  const end = Date.parse(to ?? '');
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : undefined;
}

export type RunTimeJob = Pick<AgentJob, 'createdAt' | 'startedAt' | 'finishedAt' | 'durationMs'>;

/**
 * How long the run has taken, in ms, or undefined when the row does not say. `observedAt`, when
 * the page first saw it, stands in for a missing start.
 */
export function runElapsed(
  job: RunTimeJob,
  state: RunState,
  now: number,
  observedAt: number,
): number | undefined {
  if (!isLiveRunState(state)) return recordedSpan(job.startedAt, job.finishedAt) ?? job.durationMs;
  const from = Date.parse((state === 'queued' ? job.createdAt : job.startedAt) ?? '');
  return Math.max(0, now - (Number.isFinite(from) ? from : observedAt));
}
