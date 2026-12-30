'use client';

import { useEffect, useMemo, useState, type FormEvent } from 'react';
import toast from 'react-hot-toast';
import type { ThreadMessageRequest } from '@/lib/api/pendingMessages';
import { TakenBack } from '@/lib/api/serverReach';
import type { Translator } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';
import { APIError } from '@/lib/utils/errors';
import { composerOverrides } from '../composer/ConversationComposer';
import { messageModel, messageSkills } from '../composer/messageChoices';
import { notDeliveredText, sendNowRefusal } from '../composer/PendingMessageQueue';
import type { ComposerDraftStore } from '../composer/useComposerDraft';
import { useMessageSend } from '../composer/useMessageSend';
import {
  watchPullRequestPrompt,
  watchPullRequestRequestId,
} from '../conversation/watchPullRequest';
import { isGoalRevisionConflict, writeGoal } from '../goal/goalApi';
import type { GoalCommandControls } from '../goal/useGoalCommand';
import type { AgentJob } from '../types';
import {
  recoveryRequestId,
  resumeBlocker,
  retryBlocker,
  type FollowUpAction,
  type FollowUpSubmission,
  type RecoveryInputs,
} from './runRecovery';
import { useConversationQueue, useOutgoingMessage } from './useConversationQueue';
import type { FollowUpState } from './useFollowUpState';
import { offersWatchPr } from './watchPrOffer';

/** The composer's `/goal` command, run before a send: true when the draft was one. */
type GoalCommand = GoalCommandControls['submit'];

const codeOf = (cause: unknown) => (cause instanceof APIError ? cause.code : null);

/** The key every tab shares for one action at one conversation boundary. */
function actionRequestId(action: FollowUpAction, threadId: string, latestJobId: string): string {
  return action === 'watchPr'
    ? watchPullRequestRequestId(threadId, latestJobId)
    : recoveryRequestId(action, threadId, latestJobId);
}

/**
 * What the follow-up composer sends: the draft, as the next turn or into the live one, a `/goal`
 * objective, and the messages of Watch PR, Resume and Retry. One is out at a time.
 */
export function useFollowUpSend({
  job,
  threadId,
  userId,
  onReload,
  t,
  draft,
  followUp,
  contextLost,
  isArchived,
  scroll,
}: {
  job: AgentJob;
  threadId: string;
  userId?: string;
  onReload?: () => void;
  t: Translator;
  draft: ComposerDraftStore;
  followUp: FollowUpState;
  contextLost: boolean;
  isArchived: boolean;
  scroll: { followLatest: () => void };
}) {
  const { inherited, settings, attachments, mcp, ssh, followUpBox } = followUp;
  const { choice, effort } = settings;
  const { chosenSkills, setChosenSkills, selectedSkills, setGoalHint } = followUp;
  const { action, submitting } = followUp;
  const mounted = useMountedRef();
  // The turn whose Watch PR, Resume or Retry the server has taken.
  const [acceptedJobId, setAcceptedJobId] = useState<string | null>(null);
  useEffect(() => setAcceptedJobId(null), [job.id]);
  // Omitted, the next turn keeps the previous turn's skills.
  const skillChoice =
    chosenSkills !== null ? { skill_ids: chosenSkills.map((skill) => skill.id) } : {};
  // Every goal write travels with this goal's revision, so an edit made in another tab is refused
  // rather than overwritten.
  const currentGoal = job.goal ?? null;
  const queue = useConversationQueue(job, scroll.followLatest);
  const outgoing = useOutgoingMessage({ job, queue, draft, followLatest: scroll.followLatest });
  const watchPrPrompt = watchPullRequestPrompt(job);
  const canWatchPr = offersWatchPr({
    userId,
    job,
    isArchived,
    contextLost,
    submitting,
    mcp,
    ssh,
    watchPrAcceptedJobId: acceptedJobId,
    queue,
  });
  const recoveryInputs: RecoveryInputs = {
    job,
    submitting,
    saving: mcp.saving || ssh.saving,
    acceptedJobId,
    queue,
    modelUnavailable: settings.inheritedUnavailable,
  };

  /**
   * `/goal <objective>` on an existing conversation: the platform schedules the first round from
   * the write, so no message is sent. A refusal is thrown, and the command reports it and keeps
   * the text. False if another message was out, so that nothing was written.
   */
  async function applyGoalObjective(objective: string): Promise<boolean> {
    let refusal: unknown;
    const written = await action.run(async () => {
      try {
        await writeGoal(threadId, objective, currentGoal?.revision);
      } catch (cause) {
        // Read the goal back, so the owner's retry carries its current revision.
        if (isGoalRevisionConflict(cause)) onReload?.();
        refusal = cause;
        throw cause;
      }
    }, 'goal');
    if (refusal) throw refusal;
    if (!written) return false;
    setGoalHint(null);
    onReload?.();
    return true;
  }

  async function submitFollowUp(event: FormEvent<HTMLFormElement>, command: GoalCommand) {
    event.preventDefault();
    await send(command);
  }

  /**
   * After a send that failed, keep what the draft was sent with, also when another turn has started
   * meanwhile, unless the owner has picked something else since.
   */
  function keepChoices(named: readonly number[] | null | undefined, cause: unknown) {
    settings.setChosenModel((picked) => picked ?? choice);
    settings.setChosenEffort((picked) => picked ?? effort);
    // Skills nobody picked are not kept after a refusal, which may be about them.
    const refused = cause instanceof APIError && (cause.statusCode ?? 500) < 500;
    if (!named || refused) return;
    const kept = selectedSkills.filter((skill) => named.includes(skill.id));
    setChosenSkills((picked) => picked ?? kept);
  }

  const { send, sendOwn, waiting } = useMessageSend<Exclude<FollowUpSubmission, 'draft'>>({
    action,
    threadId,
    queue,
    draft,
    files: attachments,
    blocked: contextLost || isArchived || attachments.uploading || mcp.saving || ssh.saving,
    // An idle conversation takes the message as its next turn; a busy one queues it.
    compose: async () => {
      if (settings.inheritedUnavailable) return null;
      return {
        ...(await messageSkills(chosenSkills, selectedSkills, queue.messages)),
        ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
        ...messageModel(choice, effort),
      };
    },
    onStart: (sent) => outgoing.begin(sent, attachments.sent),
    onSent: (result, name) => {
      if (name === 'draft') {
        outgoing.went(result);
        setChosenSkills(null);
      } else if (result.job && !result.pending) {
        // Keep the completed source action closed while the next turn loads.
        setAcceptedJobId(job.id);
      }
    },
    onFailed: (cause, name, message) => {
      if (name === 'draft') {
        outgoing.failed();
        keepChoices(message?.skill_ids, cause);
      }
      // An earlier send that had arrived is shown where it waits or runs.
      const moved = name !== 'draft' && codeOf(cause) === 'conversation_changed';
      const arrived = codeOf(cause) === 'message_already_arrived';
      // One taken back may have arrived too, with only its answer lost.
      const takenBack = cause instanceof TakenBack;
      if (moved || arrived || takenBack) void queue.refresh();
      if (takenBack) followUpBox.current?.focus();
    },
  });

  /**
   * Put the draft into the live turn, before the model's next tool call. What already waits was
   * left for after the turn.
   */
  async function steerNow(command: GoalCommand) {
    const drafted = draft.capture().value.trim() ? await send(command) : null;
    // Nothing to add, or nothing running: the draft became the next turn.
    if (!drafted?.pending || (drafted.pending.attachments ?? []).length) return;
    const sent = await queue.sendNow(drafted.pending);
    if (!mounted.current) return;
    if (!sent.ok) {
      action.fail(sendNowRefusal(sent.code, sent.error, t));
      return;
    }
    const reason = sent.result.not_delivered_reason;
    if (reason) toast(notDeliveredText(reason, t));
  }

  /**
   * Send an action's own message: Watch PR's, Resume's or Retry's. The owner's unsent draft stays
   * in place. It is idle-only and bound to the conversation's newest turn; the server replays its
   * receipt for another tab's same request.
   */
  async function sendAction(
    name: FollowUpAction,
    message: Pick<
      ThreadMessageRequest,
      'prompt' | 'skill_ids' | 'model' | 'model_connection_id' | 'reasoning_effort'
    >,
  ) {
    const { latestJobId } = queue;
    if (!latestJobId) return;
    await sendOwn(
      name,
      { ...message, require_idle: true, expected_latest_job_id: latestJobId },
      actionRequestId(name, threadId, latestJobId),
    );
  }

  async function watchPr() {
    if (canWatchPr) await sendAction('watchPr', { prompt: watchPrPrompt });
  }

  /** `blocked` says why it cannot run now. */
  const recovery = (
    action: 'resume' | 'retry',
    prompt: string,
    blocked: ReturnType<typeof resumeBlocker>,
  ) => ({
    run: () => {
      if (blocked) return;
      void sendAction(action, {
        prompt,
        ...skillChoice,
        ...composerOverrides(inherited, choice, effort),
      });
    },
    blocked,
  });

  const { shown } = outgoing;
  return {
    queue,
    outgoing: useMemo(() => shown && { ...shown, waiting }, [shown, waiting]),
    /** The message that waits for the server, where it is still in the box. */
    waiting: shown ? null : waiting,
    canWatchPr,
    watchPr,
    resume: recovery('resume', t('outcome.resumePrompt'), resumeBlocker(recoveryInputs)),
    retry: recovery('retry', job.prompt ?? '', retryBlocker(recoveryInputs)),
    applyGoalObjective,
    submitFollowUp,
    steerNow,
  };
}
