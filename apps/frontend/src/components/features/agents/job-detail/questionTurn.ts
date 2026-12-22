import type { AgentJobApi } from '@/lib/api/agents';
import { latestJob } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * The turn whose native question the composer answers, the conversation's latest, and whether it
 * can take an answer.
 */
export function questionTurnOf(
  job: Pick<AgentJob, 'id' | 'threadId' | 'turnNo' | 'currentAttemptId' | 'state'>,
  threadJobs: readonly AgentJobApi[],
  contextLost: boolean,
) {
  const latest = latestJob(threadJobs.filter((turn) => turn.thread_id === job.threadId));
  if (latest && latest.turn_no > job.turnNo) {
    return {
      id: latest.id,
      attemptId: latest.current_attempt_id,
      active:
        latest.state === 'running' && !latest.cancel_requested && latest.native_state !== 'lost',
    };
  }
  return {
    id: job.id,
    attemptId: job.currentAttemptId,
    active: job.state === 'running' && !contextLost,
  };
}
