// What the card of a run that stopped or failed offers (`RunRecoveryActions`):
// Resume, Retry and a fork from an earlier run. `/retry` sends a run's message
// again by the same rules.
//
// Resume and Retry send a message the way Watch PR does: by themselves,
// leaving the draft alone, as an idle-only action bound to the run, which the
// server refuses if any turn or waiting message has come since.

import type { TranslationKey } from '@/lib/i18n/translate';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import type { PendingQueue } from '../composer/usePendingMessages';
import { hasLostContext, isActiveConversationState, isActiveJobState } from '../conversationJob';
import { hasForkWorkspace, offersFork } from '../fork/forkAvailability';
import type { AgentJob } from '../types';

/** A message the follow-up composer's actions send by themselves, leaving the draft alone. */
export type FollowUpAction = 'watchPr' | 'resume' | 'retry';

/** What the follow-up composer is sending: the draft, or an action's own message. */
export type FollowUpSubmission = 'draft' | FollowUpAction;

/** The key every tab shares for Resume or Retry at one conversation boundary. */
export function recoveryRequestId(
  action: 'resume' | 'retry',
  threadId: string,
  latestJobId: string,
): string {
  return `${action}:v1:${threadId}:${latestJobId}`;
}

/** What decides whether a run's Resume or Retry can send now. */
export interface RecoveryInputs {
  job: Pick<
    AgentJob,
    | 'id'
    | 'state'
    | 'conversationState'
    | 'prompt'
    | 'goalTurn'
    | 'threadPreview'
    | 'attachmentCount'
  >;
  submitting: FollowUpSubmission | null;
  /** The composer is saving its MCP or SSH choice. */
  saving: boolean;
  /** The run whose action message the server already accepted. */
  acceptedJobId: string | null;
  queue: Pick<PendingQueue, 'loaded' | 'latestJobId' | 'messages' | 'resuming'>;
  /** The model the next run would use cannot run. */
  modelUnavailable: boolean;
}

/** Something is running or being sent in this task, or its queue is not read yet. */
function busy({ job, submitting, saving, acceptedJobId, queue }: RecoveryInputs): boolean {
  return (
    isActiveJobState(job.state) ||
    isActiveConversationState(job.conversationState) ||
    Boolean(submitting) ||
    saving ||
    queue.resuming ||
    !queue.loaded ||
    acceptedJobId === job.id
  );
}

/** Why a message cannot be sent for this run now, the first that applies, or null. */
export function resumeBlocker(inputs: RecoveryInputs): TranslationKey | null {
  if (busy(inputs)) return 'recovery.busy';
  if (inputs.queue.latestJobId !== inputs.job.id) return 'recovery.notLatest';
  if (inputs.queue.messages.length > 0) return 'recovery.waiting';
  return inputs.modelUnavailable ? 'recovery.model' : null;
}

/**
 * Why Retry cannot send this run's message again now, or null.
 *
 * Only its owner's own words go again, and only whole: a goal round's prompt
 * is the platform's, and a transcript page's bounded copy may have lost the
 * prompt's end. Its files cannot go with it, since each upload belongs to the
 * one message it was attached to (as `useSignInAgain` says).
 */
export function retryBlocker(inputs: RecoveryInputs): TranslationKey | null {
  const { job } = inputs;
  if (job.goalTurn?.source === 'goal' || job.threadPreview || !job.prompt?.trim()) {
    return 'recovery.noMessage';
  }
  if (job.attachmentCount) return 'recovery.files';
  return resumeBlocker(inputs);
}

/** One of the card's actions: what it does, why it cannot now, and whether it is sending. */
export interface RecoveryAction {
  run: () => void;
  blocked: TranslationKey | null;
  busy: boolean;
}

/** What the card of a run that stopped or failed offers, beside saying what happened. */
export interface RunRecovery {
  /** Ask the agent to continue. Absent when the run never started. */
  resume?: RecoveryAction;
  /** Send the run's message again. Absent when it has none of its owner's. */
  retry?: RecoveryAction;
  /**
   * Fork from the last earlier run a fork can start from. Its button is a
   * `ForkActionButton`, so it is unavailable, with the page's reason, exactly
   * when the messages' Fork from here is (`messageForkBlocked`).
   */
  fork?: { runNumber: number; onFork: () => void };
}

/** Failures a message sent again would meet again, or whose card offers its own way on. */
const NOT_RECOVERABLE: ReadonlySet<string> = new Set([
  'repository_too_large',
  'site_misconfigured',
  'subscription_sign_in_required',
]);

/**
 * Whether the run's card offers a way on: it stopped or failed, it is the
 * conversation's newest, and the task can take another message. A goal round
 * is the platform's; its goal's own controls continue it.
 */
function recoverable(job: AgentJob, laterTurn: boolean): boolean {
  return (
    (job.state === 'cancelled' || job.state === 'failed') &&
    !laterTurn &&
    !job.archivedAt &&
    !hasLostContext(job) &&
    job.goalTurn?.source !== 'goal' &&
    !NOT_RECOVERABLE.has(job.failureCause ?? '')
  );
}

/**
 * The card's actions for `job`, or undefined when it offers none.
 *
 * The fork starts from the last earlier run a fork can start from, the anchor
 * Edit & rewind uses (`useJobConversation`), and goes through the page's one
 * Fork confirmation. It is offered where that run's Fork from here is: the
 * task has a workspace to share and the run offers a fork (`offersFork`). A
 * stopped or failed run is never an anchor itself.
 */
export function runRecovery({
  job,
  laterTurn,
  submitting,
  resume,
  retry,
  fork,
}: {
  job: AgentJob;
  /** The page shows an earlier run: the conversation has a later one. */
  laterTurn: boolean;
  submitting: FollowUpSubmission | null;
  resume: Omit<RecoveryAction, 'busy'>;
  retry: Omit<RecoveryAction, 'busy'>;
  fork: {
    turns: readonly ConversationTurnDescription[];
    anchorJobId?: string;
    forkFrom: (anchorJobId: string) => void;
  };
}): RunRecovery | undefined {
  if (!recoverable(job, laterTurn)) return undefined;
  const anchor = hasForkWorkspace(job)
    ? fork.turns.find((turn) => turn.jobId === fork.anchorJobId && offersFork(turn))
    : undefined;
  return {
    ...(job.attempts.length > 0 ? { resume: { ...resume, busy: submitting === 'resume' } } : {}),
    ...(retry.blocked === 'recovery.noMessage'
      ? {}
      : { retry: { ...retry, busy: submitting === 'retry' } }),
    ...(anchor
      ? { fork: { runNumber: anchor.displayNo, onFork: () => fork.forkFrom(anchor.jobId) } }
      : {}),
  };
}
