import type { PendingQueue } from '../composer/usePendingMessages';
import { isActiveConversationState, isActiveJobState, isSuccessfulState } from '../conversationJob';
import type { AgentJob } from '../types';
import type { FollowUpSubmission } from './runRecovery';

/** What decides whether the turn on screen offers Watch PR. */
export interface WatchPrOfferInputs {
  userId?: string;
  job: Pick<AgentJob, 'id' | 'state' | 'prUrl' | 'workspacePrUrl' | 'conversationState'> &
    Partial<Pick<AgentJob, 'workspacePullRequests'>>;
  isArchived: boolean;
  contextLost: boolean;
  submitting: FollowUpSubmission | null;
  mcp: { saving: boolean };
  ssh: { saving: boolean };
  /** The turn whose Watch PR message the server already accepted. */
  watchPrAcceptedJobId: string | null;
  queue: Pick<PendingQueue, 'loaded' | 'latestJobId' | 'latestJobState' | 'messages' | 'resuming'>;
}

/** The owner's turn finished with a pull request, and its conversation can take a message. */
function turnAllowsWatchPr({ userId, job, isArchived, contextLost }: WatchPrOfferInputs) {
  return (
    userId &&
    (job.prUrl ?? job.workspacePrUrl ?? job.workspacePullRequests?.[0]?.url) &&
    isSuccessfulState(job.state) &&
    !isActiveJobState(job.state) &&
    !isArchived &&
    !contextLost
  );
}

/** Nothing else is being sent or saved, and this turn's Watch PR was not already accepted. */
function composerAllowsWatchPr({
  job,
  submitting,
  mcp,
  ssh,
  watchPrAcceptedJobId,
}: WatchPrOfferInputs) {
  return !submitting && !mcp.saving && !ssh.saving && watchPrAcceptedJobId !== job.id;
}

// An idle send resumes a paused queue oldest-first, so wait until the queue is known to have no
// other work.
function queueAllowsWatchPr({ job, queue }: WatchPrOfferInputs) {
  const conversationBusy = isActiveConversationState(job.conversationState);
  return (
    queue.loaded &&
    queue.latestJobId &&
    ['succeeded', 'failed', 'cancelled'].includes(queue.latestJobState ?? '') &&
    queue.messages.length === 0 &&
    !queue.resuming &&
    !conversationBusy
  );
}

export function offersWatchPr(inputs: WatchPrOfferInputs): boolean {
  return Boolean(
    turnAllowsWatchPr(inputs) && composerAllowsWatchPr(inputs) && queueAllowsWatchPr(inputs),
  );
}
