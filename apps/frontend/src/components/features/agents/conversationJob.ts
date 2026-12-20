import type { AgentJobApi } from '@/lib/api/agents';
import type { AgentJob, AgentJobState, ConversationState } from './types';

export function latestJob(jobs: readonly AgentJobApi[]): AgentJobApi | undefined {
  return jobs.reduce<AgentJobApi | undefined>(
    (latest, job) => (!latest || job.turn_no > latest.turn_no ? job : latest),
    undefined,
  );
}
/** The conversation's newest turn when it is later than `turnNo`, as on an earlier turn's URL. */
export function laterTurn(jobs: readonly AgentJobApi[], turnNo: number): AgentJobApi | undefined {
  const newest = latestJob(jobs);
  return newest && newest.turn_no > turnNo ? newest : undefined;
}
/**
 * Whether a turn or a conversation is queued or running. A turn's state, as
 * the API sends it or as the page shows it, and a conversation's state spell
 * these two the same.
 */
export function isActiveJobState(state: string | null | undefined): boolean {
  return state === 'queued' || state === 'running';
}
/**
 * {@link isActiveJobState} for a conversation's state, typed so that a turn's
 * state cannot be passed by mistake.
 */
export function isActiveConversationState(state: ConversationState | null | undefined): boolean {
  return isActiveJobState(state);
}
/** Whether a turn finished: `done` with a pull request, `needs_review` without one. */
export function isSuccessfulState(state: AgentJobState | undefined): boolean {
  return state === 'done' || state === 'needs_review';
}
export function isBusyJob(job: AgentJobApi): boolean {
  return isActiveJobState(job.state) || isActiveConversationState(job.conversation_state);
}
export function hasLostContext(job: Pick<AgentJob, 'nativeState' | 'contextStatus'>): boolean {
  return job.nativeState === 'lost' || job.contextStatus === 'lost';
}
/**
 * What ended a lost chat's native session, as far as the turn's own fields
 * say, or `undefined` while the session is intact.
 *
 * `contextStatus` is this turn's attempt's: the host stamps it `new`, `live`
 * or `restored` as the attempt runs, and it becomes `lost` only when the
 * turn's own end lost the session. `nativeState` is the chat's state now.
 * - `stop`: the turn was stopped, and its agent did not end the stopped turn
 *   itself, so the session could not be kept.
 * - `run`: the turn ended some other way before its session was saved.
 * - `sandbox`: the turn ran and kept the session, and nothing ran after it,
 *   so the sandbox itself was lost later: deleted, or lost with its server.
 * - `unknown`: the turn never ran, or a later turn exists.
 */
export function lostContextCause(
  job: Pick<AgentJob, 'state' | 'nativeState' | 'contextStatus'>,
  laterTurn = false,
): 'stop' | 'run' | 'sandbox' | 'unknown' | undefined {
  if (job.contextStatus === 'lost') return job.state === 'cancelled' ? 'stop' : 'run';
  if (job.nativeState !== 'lost') return undefined;
  return job.contextStatus && !laterTurn ? 'sandbox' : 'unknown';
}
/**
 * The chat's sandbox stopped while idle, with its agent's session saved. Its
 * next message starts the same container again (or restores it from its
 * checkpoint on another server) and resumes that session, files included.
 */
export function sandboxAsleep(
  job: Pick<AgentJob, 'nativeState' | 'residentState' | 'state' | 'conversationState'>,
): boolean {
  return (
    job.nativeState === 'ready' &&
    job.residentState === 'stopped' &&
    !isActiveJobState(job.state) &&
    !isActiveConversationState(job.conversationState)
  );
}
/**
 * Why a turn that did not finish stopped: the runner's own note, or for a
 * failure without one, `missing` (in the reader's language where the caller
 * has a translator).
 */
export function ownerRunNote(
  job: AgentJob,
  missing = 'The run stopped before it could finish. No failure details were recorded.',
): string | undefined {
  if (isSuccessfulState(job.state)) return undefined;
  return job.stateNote || (job.state === 'failed' ? missing : undefined);
}
export function latestAttempt(job: AgentJob): number {
  return job.currentAttemptNo ?? job.attempts.at(-1)?.no ?? 0;
}
/**
 * Whether the chat ever had a workspace: its sandbox, made when a host first
 * takes one of its turns, or a turn's own changes. A chat whose turns were all
 * stopped before that ran nothing, so it saved nothing to continue from or to
 * download.
 */
export function workspaceStarted(job: Pick<AgentJob, 'sandboxId' | 'diffFiles'>): boolean {
  return Boolean(job.sandboxId) || job.diffFiles.length > 0;
}
