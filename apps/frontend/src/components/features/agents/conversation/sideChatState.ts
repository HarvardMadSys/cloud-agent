import type { AgentJobApi } from '@/lib/api/agents';
import {
  hasLostContext,
  isActiveConversationState,
  isActiveJobState,
  isSuccessfulState,
  latestJob,
} from '../conversationJob';
import type { PendingQueue } from '../composer/usePendingMessages';
import type { AgentJob } from '../types';
import type { SideChatTab } from '../workspace/useWorkspaceTabs';
import { codeReviewFixPrompt } from './codeReview';
import type { ConversationTurnDescription } from './conversationTurnNavigation';
import { isLiveTranscript } from './transcriptStatus';

export function sideChatBusy(submitting: boolean, active: boolean, status: string): boolean {
  return submitting || (active && status === 'preparing');
}

/**
 * The side chat's running turn, whose newest status is current. The pane
 * always shows its newest turn's latest attempt, which is the live one.
 */
export function liveTurnOf(
  current: AgentJob | null,
  turns: readonly ConversationTurnDescription[],
): ConversationTurnDescription | undefined {
  if (!current || !isLiveTranscript(current, true)) return undefined;
  return turns.find((turn) => turn.isCurrent && turn.jobId === current.id);
}

/**
 * The loaded turn the side chat shows, and what it can do with it. A loaded
 * job is the side chat's own (`belongsToSide`) when it is in the session's
 * conversation and sandbox, and that sandbox is the source's.
 */
export function sideChatTurnState({
  session,
  job,
  sourceJob,
  status,
  loading,
  loadError,
}: {
  session: { threadId?: string; sandboxId: string; jobId?: string } | null;
  job: AgentJob | null;
  sourceJob: Pick<AgentJob, 'sandboxId'>;
  status: string;
  loading: boolean;
  loadError: string | null;
}) {
  const belongsToSide = Boolean(
    session &&
    job &&
    job.threadId === session.threadId &&
    job.sandboxId === session.sandboxId &&
    job.sandboxId === sourceJob.sandboxId,
  );
  const current = belongsToSide && job?.id === session?.jobId ? job : null;
  const ready = Boolean(status === 'ready' && current && !loading && !loadError);
  const running = isActiveJobState(current?.state);
  const unavailable = Boolean(current?.archivedAt || (current && hasLostContext(current)));
  return { belongsToSide, current, ready, running, unavailable };
}

/**
 * Whether the side chat shows its code review's fix button
 * (`completedReview`: the review it sent is its newest turn and succeeded) and
 * whether the button can start a fix now (`canFixReview`).
 */
export function sideChatReview({
  tab,
  session,
  current,
  turns,
  threadJobs,
  ready,
  unavailable,
  submitting,
  queue,
}: {
  tab: Pick<SideChatTab, 'reviewPrompt'>;
  session: { reviewSent?: boolean } | null;
  current: AgentJob | null;
  turns: readonly Pick<ConversationTurnDescription, 'jobId'>[];
  threadJobs: readonly AgentJobApi[];
  ready: boolean;
  unavailable: boolean;
  submitting: boolean;
  queue: Pick<PendingQueue, 'messages'>;
}) {
  const completedReview = Boolean(
    tab.reviewPrompt &&
    session?.reviewSent &&
    current?.prompt === tab.reviewPrompt &&
    isSuccessfulState(current?.state) &&
    turns.some((turn) => turn.jobId === current.id) &&
    latestJob(threadJobs)?.id === current.id,
  );
  const canFixReview = Boolean(
    completedReview &&
    ready &&
    !unavailable &&
    !isActiveConversationState(current?.conversationState) &&
    !submitting &&
    !queue.messages.some((message) => message.prompt === codeReviewFixPrompt),
  );
  return { completedReview, canFixReview };
}
