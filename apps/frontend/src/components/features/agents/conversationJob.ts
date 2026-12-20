import type { AgentJobApi } from '@/lib/api/agents';
import type { AgentJob } from './types';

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
export function isActiveJobState(state: string | undefined): boolean {
  return state === 'queued' || state === 'running';
}
export function isActiveConversationState(state: string | null | undefined): boolean {
  return state === 'running' || state === 'queued';
}
export function isBusyJob(job: AgentJobApi): boolean {
  return isActiveJobState(job.state) || isActiveConversationState(job.conversation_state);
}
export function hasLostContext(job: Pick<AgentJob, 'nativeState' | 'contextStatus'>): boolean {
  return job.nativeState === 'lost' || job.contextStatus === 'lost';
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
  if (job.state === 'done' || job.state === 'needs_review') return undefined;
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
