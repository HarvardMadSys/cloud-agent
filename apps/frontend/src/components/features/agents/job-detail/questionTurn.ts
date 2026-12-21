import type { AgentJobApi } from '@/lib/api/agents';
import { latestJob } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * The turn whose native question the composer answers: the turn on screen, or
 * the conversation's latest turn once there is a later one, and whether that
 * turn is still running and can take an answer.
 */
export function questionTurnOf(
  job: Pick<AgentJob, 'id' | 'threadId' | 'turnNo' | 'currentAttemptId' | 'state'>,
  threadJobs: readonly AgentJobApi[],
  contextLost: boolean,
) {
  const { threadId } = job;
  const latestQuestionTurn = latestJob(threadJobs.filter((turn) => turn.thread_id === threadId));
  let questionTurn = {
    id: job.id,
    attemptId: job.currentAttemptId,
    active: job.state === 'running' && !contextLost,
  };
  if (latestQuestionTurn && latestQuestionTurn.turn_no > job.turnNo) {
    questionTurn = {
      id: latestQuestionTurn.id,
      attemptId: latestQuestionTurn.current_attempt_id,
      active:
        latestQuestionTurn.state === 'running' &&
        !latestQuestionTurn.cancel_requested &&
        latestQuestionTurn.native_state !== 'lost',
    };
  }
  return questionTurn;
}
