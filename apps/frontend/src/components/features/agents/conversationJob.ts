import type { AgentJobApi } from '@/lib/api/agents';
import type { AgentJob, AgentJobState, ConversationState } from './types';

export function latestJob(jobs: readonly AgentJobApi[]): AgentJobApi | undefined {
  return jobs.reduce<AgentJobApi | undefined>(
    (latest, job) => (!latest || job.turn_no > latest.turn_no ? job : latest),
    undefined,
  );
}
/** The conversation's newest turn when it is later than `turnNo`. */
export function laterTurn(jobs: readonly AgentJobApi[], turnNo: number): AgentJobApi | undefined {
  const newest = latestJob(jobs);
  return newest && newest.turn_no > turnNo ? newest : undefined;
}
export function isActiveJobState(state: string | null | undefined): boolean {
  return state === 'queued' || state === 'running';
}
export function isActiveConversationState(state: ConversationState | null | undefined): boolean {
  return isActiveJobState(state);
}
/** `done` has a pull request, `needs_review` none. */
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
 * What ended a lost chat's native session, or `undefined` while it is intact. `contextStatus` is
 * this turn's attempt's and becomes `lost` only when the turn's own end lost the session;
 * `nativeState` is the chat's now. `sandbox`: lost after this turn kept it. `unknown`: the turn
 * never ran, or a later turn exists.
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
 * What is known to end every command a settled turn left in the background, whatever the turn
 * recorded of them; `undefined` while one may still run. `stop`: Stop ends what its run started.
 * `sandbox`: the chat's sandbox stopped. `archive`: the platform ends an archived task's commands
 * within a minute. A lost session or a restarting agent process proves no end: a command can
 * outlive the process that started it.
 */
export function commandsEndedBy(
  job: Pick<AgentJob, 'state' | 'nativeState' | 'contextStatus' | 'residentState' | 'archivedAt'>,
): 'stop' | 'sandbox' | 'archive' | undefined {
  if (hasLostContext(job)) return undefined;
  if (job.state === 'cancelled') return 'stop';
  if (job.nativeState === 'ready' && job.residentState === 'stopped') return 'sandbox';
  return job.archivedAt ? 'archive' : undefined;
}
/** The sandbox stopped while idle with its session saved; the next message resumes it. */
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
/** Why a turn that did not finish stopped; `missing` is for a failure without a note. */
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
/** How many files the workspace changed, as the last read of it says. */
export function changedFileCount(
  job: Pick<AgentJob, 'diffFiles' | 'workspaceChangeCount'>,
): number {
  return job.workspaceChangeCount ?? job.diffFiles.length;
}
/** `changedFileCount`, or `undefined` until a read has answered, or when it failed. */
export function knownChangeCount(
  job: Pick<
    AgentJob,
    | 'diffFiles'
    | 'workspaceChangeCount'
    | 'workspaceGitMetadataPending'
    | 'workspaceGitMetadataFailed'
  >,
): number | undefined {
  const unread = job.workspaceGitMetadataPending || job.workspaceGitMetadataFailed;
  return unread ? undefined : changedFileCount(job);
}
/** Whether the chat ever had a workspace: its sandbox, or a turn's own changes. */
export function workspaceStarted(
  job: Pick<AgentJob, 'sandboxId' | 'diffFiles' | 'workspaceChangeCount'>,
): boolean {
  return Boolean(job.sandboxId) || changedFileCount(job) > 0;
}
