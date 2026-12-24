'use client';

import { useRef, type FormEvent, type MutableRefObject } from 'react';
import toast from 'react-hot-toast';
import {
  submitThreadMessage,
  type ThreadMessageRequest,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { APIError, failureText } from '@/lib/utils/errors';
import { composerOverrides } from '../composer/ConversationComposer';
import { alreadyArrivedText, messageModel, messageSkills } from '../composer/messageChoices';
import { notDeliveredText } from '../composer/PendingMessageQueue';
import type { ComposerDraftStore } from '../composer/useComposerDraft';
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
  type RecoveryInputs,
} from './runRecovery';
import { useConversationQueue, useOutgoingMessage } from './useConversationQueue';
import type { FollowUpState } from './useFollowUpState';
import { offersWatchPr } from './watchPrOffer';

/** The composer's `/goal` command, run before a send: true when the draft was one. */
type GoalCommand = GoalCommandControls['submit'];

/** The key every tab shares for one action at one conversation boundary. */
function actionRequestId(action: FollowUpAction, threadId: string, latestJobId: string): string {
  return action === 'watchPr'
    ? watchPullRequestRequestId(threadId, latestJobId)
    : recoveryRequestId(action, threadId, latestJobId);
}

const ACTION_FAILED: Record<FollowUpAction, TranslationKey> = {
  watchPr: 'watchPr.sendFailed',
  resume: 'outcome.resumeFailed',
  retry: 'outcome.retryFailed',
};

/**
 * What the follow-up composer sends: the draft, as the next turn or into the live one, a `/goal`
 * objective, and Watch PR's own message. A send and an action guard each other through the
 * follow-up state's request refs.
 */
export function useFollowUpSend({
  job,
  threadId,
  userId,
  onReload,
  t,
  draft,
  currentDraftScope,
  composerMounted,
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
  /** The draft's scope as of the latest render. */
  currentDraftScope: MutableRefObject<string>;
  composerMounted: { readonly current: boolean };
  followUp: FollowUpState;
  contextLost: boolean;
  isArchived: boolean;
  scroll: { followLatest: () => void };
}) {
  const { inherited, settings, attachments, mcp, ssh } = followUp;
  const { choice, effort } = settings;
  const { chosenSkills, setChosenSkills, selectedSkills, setGoalHint } = followUp;
  const { submitting, setSubmitting, sendRequestedRef, actionRequestedRef } = followUp;
  const { actionAcceptedJobId, setActionAcceptedJobId, setActionError } = followUp;
  // True only while the draft's own command starts (`startCommand`).
  const commandStartingRef = useRef(false);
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
    watchPrAcceptedJobId: actionAcceptedJobId,
    queue,
  });
  const recoveryInputs: RecoveryInputs = {
    job,
    submitting,
    saving: mcp.saving || ssh.saving,
    acceptedJobId: actionAcceptedJobId,
    queue,
    modelUnavailable: settings.inheritedUnavailable,
  };

  /**
   * `/goal <objective>` on an existing conversation: the platform schedules the first round from
   * the write, so no message is sent. A refusal is thrown, and the command reports it and keeps
   * the text.
   */
  async function applyGoalObjective(objective: string): Promise<void> {
    try {
      await writeGoal(threadId, objective, currentGoal?.revision);
    } catch (cause) {
      // Read the goal back, so the owner's retry carries its current revision.
      if (isGoalRevisionConflict(cause)) onReload?.();
      throw cause;
    }
    setGoalHint(null);
    setActionError(null);
    onReload?.();
  }

  async function submitFollowUp(event: FormEvent<HTMLFormElement>, command: GoalCommand) {
    event.preventDefault();
    await sendDraft(command);
  }

  /** Read when the send starts: the request refs change without a render. */
  function sendBlocked() {
    return (
      sendRequestedRef.current ||
      actionRequestedRef.current ||
      contextLost ||
      isArchived ||
      attachments.uploading ||
      mcp.saving ||
      ssh.saving
    );
  }

  /**
   * Run the command the draft holds, if it is one. A command such as `/retry` starts its own send
   * while this draft's guard is still held, so the guard lets that one start.
   */
  function startCommand(command: GoalCommand): Promise<boolean> {
    commandStartingRef.current = true;
    try {
      return command();
    } finally {
      commandStartingRef.current = false;
    }
  }

  /**
   * Another action is on its way, or the draft is, unless the draft is the command starting this
   * one.
   */
  function actionSendBlocked() {
    const drafting = sendRequestedRef.current && !commandStartingRef.current;
    return actionRequestedRef.current || drafting;
  }

  /** Why nothing was sent. An earlier send that had arrived is shown where it waits or runs. */
  function sendFailure(cause: unknown, fallback: string): string {
    const arrived = alreadyArrivedText(cause, t);
    if (arrived) void queue.refresh();
    return arrived ?? failureText(cause, fallback);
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

  /** Send what the composer holds; the result, or `null` if nothing went. */
  async function sendDraft(command: GoalCommand): Promise<ThreadMessageResultApi | null> {
    if (sendBlocked()) return null;
    const snapshot = draft.capture();
    const prompt = snapshot.value.trim();
    if (!prompt) return null;
    sendRequestedRef.current = true;
    setSubmitting('draft');
    setActionError(null);
    let skills: Pick<ThreadMessageRequest, 'skill_ids'> = {};
    try {
      if (await startCommand(command)) return null;
      if (settings.inheritedUnavailable) return null;
      // An idle conversation takes the message as its next turn; a busy one queues it.
      skills = await messageSkills(chosenSkills, selectedSkills, queue.messages);
      const request = submitThreadMessage(threadId, {
        prompt,
        ...skills,
        ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
        ...messageModel(choice, effort),
      });
      const result = await attachments.whileSending(
        outgoing.send(snapshot, request, attachments.sent),
      );
      if (!composerMounted.current || currentDraftScope.current !== snapshot.scope) return result;
      queue.apply(result);
      // The queued message retains its uploads.
      setChosenSkills(null);
      attachments.reset();
      return result;
    } catch (cause: unknown) {
      if (!composerMounted.current || currentDraftScope.current !== snapshot.scope) return null;
      keepChoices(skills.skill_ids, cause);
      setActionError(sendFailure(cause, t('transcript.sendFailed')));
      return null;
    } finally {
      sendRequestedRef.current = false;
      // An action the draft's command started is still sending, and says so.
      if (composerMounted.current) {
        setSubmitting((current) => (current === 'draft' ? null : current));
      }
    }
  }

  /**
   * Put the draft into the live turn, before the model's next tool call. What already waits was
   * left for after the turn.
   */
  async function steerNow(command: GoalCommand) {
    const { scope, value } = draft.capture();
    const drafted = value.trim() ? await sendDraft(command) : null;
    if (!composerMounted.current || currentDraftScope.current !== scope) return;
    // Nothing to add, or nothing running: the draft became the next turn.
    if (!drafted?.pending || (drafted.pending.attachments ?? []).length) return;
    const sent = await queue.sendNow(drafted.pending);
    if (!composerMounted.current || currentDraftScope.current !== scope) return;
    if (!sent.ok) {
      setActionError(sent.error);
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
    action: FollowUpAction,
    message: Pick<
      ThreadMessageRequest,
      'prompt' | 'skill_ids' | 'model' | 'model_connection_id' | 'reasoning_effort'
    >,
  ) {
    const latestJobId = queue.latestJobId;
    if (!latestJobId || actionSendBlocked()) return;
    const actionScope = currentDraftScope.current;
    actionRequestedRef.current = true;
    setSubmitting(action);
    setActionError(null);
    try {
      const result = await submitThreadMessage(
        threadId,
        { ...message, require_idle: true, expected_latest_job_id: latestJobId },
        { requestId: actionRequestId(action, threadId, latestJobId) },
      );
      if (!composerMounted.current || currentDraftScope.current !== actionScope) return;
      // Keep the completed source action closed while the next turn loads.
      if (result.job && !result.pending) setActionAcceptedJobId(job.id);
      queue.apply(result);
    } catch (cause: unknown) {
      if (!composerMounted.current || currentDraftScope.current !== actionScope) return;
      if (cause instanceof APIError && cause.code === 'conversation_changed') void queue.refresh();
      setActionError(sendFailure(cause, t(ACTION_FAILED[action])));
    } finally {
      actionRequestedRef.current = false;
      if (composerMounted.current) setSubmitting(null);
    }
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

  return {
    queue,
    outgoing,
    canWatchPr,
    watchPr,
    resume: recovery('resume', t('outcome.resumePrompt'), resumeBlocker(recoveryInputs)),
    retry: recovery('retry', job.prompt ?? '', retryBlocker(recoveryInputs)),
    applyGoalObjective,
    submitFollowUp,
    steerNow,
  };
}
