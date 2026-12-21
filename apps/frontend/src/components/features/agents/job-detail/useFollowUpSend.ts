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
import { withGoalCommand } from '../composer/composerCommands';
import { composerOverrides } from '../composer/ConversationComposer';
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

/** What each action says when its message could not be sent. */
const ACTION_FAILED: Record<FollowUpAction, TranslationKey> = {
  watchPr: 'watchPr.sendFailed',
  resume: 'outcome.resumeFailed',
  retry: 'outcome.retryFailed',
};

/**
 * What the follow-up composer sends: the draft, as the next turn or into the
 * live one, a `/goal` objective, and Watch PR's own message. It also holds the
 * conversation's waiting messages and the sent message the page shows until
 * its turn arrives. A send and Watch PR guard each other through the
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
  const { setValue: setFollowUp } = draft;
  const { inherited, settings, attachments, mcp, ssh } = followUp;
  const { choice, effort } = settings;
  const { chosenSkills, setChosenSkills, setGoalHint, followUpBox, readingFiles } = followUp;
  const { submitting, setSubmitting, sendRequestedRef, actionRequestedRef } = followUp;
  const { actionAcceptedJobId, setActionAcceptedJobId, setActionError } = followUp;
  // True only while the draft's own command starts (`startCommand`).
  const commandStartingRef = useRef(false);
  // The skills chosen in the box. Omitted, the next turn keeps the previous turn's.
  const skillChoice =
    chosenSkills !== null ? { skill_ids: chosenSkills.map((skill) => skill.id) } : {};
  // The goal this conversation already has, as the page last read it. Every
  // goal write travels with this revision, so an edit made in another tab is
  // refused rather than silently overwritten.
  const currentGoal = job.goal ?? null;
  // The conversation's waiting messages, and the page moved to each new turn.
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
  const resumeBlocked = resumeBlocker(recoveryInputs);
  const retryBlocked = retryBlocker(recoveryInputs);

  /**
   * The plus menu's Goal row: put `/goal ` in the box and leave the caret after
   * it. Nothing opens, because there is nothing left to open — the band above
   * the messages is where a goal is read and managed, and this row is how the
   * sentence that sets one gets started.
   */
  function insertGoalCommand() {
    setGoalHint(null);
    setFollowUp(withGoalCommand);
    followUpBox.current?.focus();
  }

  /**
   * `/goal <objective>` on a conversation that already exists.
   *
   * The thread's own endpoint, not a message: the owner's set *is* the
   * authorization, and the platform schedules the first round from it, so
   * nothing has to be sent that says "begin". A refusal is thrown rather than
   * drawn here — the command reports it and keeps the text, because the retry
   * is the same command.
   */
  async function applyGoalObjective(objective: string): Promise<void> {
    try {
      // No round bound travels with it: the goal the owner asked for is
      // bounded by nothing. A bound the conversation already carries is a
      // choice somebody made elsewhere, and replacing the objective does not
      // silently restate it — nor silently drop it, which is why the field is
      // simply absent here rather than echoed back.
      await writeGoal(threadId, objective, currentGoal?.revision);
    } catch (cause) {
      // The revision this page held is the stale thing the server just
      // refused, so the conversation has to be read back before the owner
      // tries again. The refusal itself still travels: the command keeps the
      // text, and the retry is the same command.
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

  /**
   * Whether a send must not start now: a send or Watch PR is already on its
   * way, the conversation cannot take a message, or the composer is still
   * uploading, reading files or saving its MCP or SSH choice. It is read when
   * the send starts: the request refs change without a render.
   */
  function sendBlocked() {
    return (
      sendRequestedRef.current ||
      actionRequestedRef.current ||
      contextLost ||
      isArchived ||
      attachments.uploading ||
      readingFiles ||
      mcp.saving ||
      ssh.saving
    );
  }

  /**
   * Run the command the draft holds, if it is one. A command that acts on the
   * task (`/retry`) starts its own send at once, while this draft's guard is
   * still held, so the guard lets that one send start. The flag is down again
   * before the command's first wait.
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
   * Whether an action's own message must not start now: another is on its
   * way, or the draft is, unless the draft is the command starting this one.
   */
  function actionSendBlocked() {
    const drafting = sendRequestedRef.current && !commandStartingRef.current;
    return actionRequestedRef.current || drafting;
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
    try {
      // Commands use their own operation and are never queued as messages.
      if (await startCommand(command)) return null;
      if (settings.inheritedUnavailable) return null;
      // One request whatever the conversation is doing: idle, the message is the
      // next turn, which ``outgoing`` shows until the page does; busy, it waits in
      // the queue above the composer. ``queue.apply`` shows the card or moves to the turn.
      const request = submitThreadMessage(threadId, {
        prompt,
        ...skillChoice,
        ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
        // Omitted controls inherit the parent's model, source and effort: the
        // latest turn's, which need not be the one on screen.
        ...composerOverrides(inherited, choice, effort),
      });
      const result = await attachments.whileSending(outgoing.send(snapshot, request));
      if (!composerMounted.current || currentDraftScope.current !== snapshot.scope) return result;
      queue.apply(result);
      // The queued message retains its uploads; the next draft starts without them.
      setChosenSkills(null);
      attachments.reset();
      return result;
    } catch (cause: unknown) {
      if (!composerMounted.current || currentDraftScope.current !== snapshot.scope) return null;
      setActionError(failureText(cause, t('transcript.sendFailed')));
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
   * Cmd/Ctrl+Enter while a turn that can take it is live: the draft goes into
   * that turn, before the model's next tool call, instead of after it. Only the
   * draft: what already waits was left for after the turn, and each has its
   * own ↑ for changing that.
   */
  async function steerNow(command: GoalCommand) {
    const { scope, value } = draft.capture();
    const drafted = value.trim() ? await sendDraft(command) : null;
    if (!composerMounted.current || currentDraftScope.current !== scope) return;
    // Nothing to add, or nothing running: the draft simply became the next turn.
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
   * Send an action's own message: Watch PR's, Resume's or Retry's. Unsent
   * text, uploads and composer selections belong to the owner's next message
   * and stay in place. The message is an idle-only action bound to the
   * conversation's newest turn, and the server replays its receipt under the
   * thread lock, including for another tab viewing a different turn of the
   * same conversation. Fresh requests refuse atomically if its queue changes.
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
      setActionError(failureText(cause, t(ACTION_FAILED[action])));
    } finally {
      actionRequestedRef.current = false;
      if (composerMounted.current) setSubmitting(null);
    }
  }

  async function watchPr() {
    if (canWatchPr) await sendAction('watchPr', { prompt: watchPrPrompt });
  }

  /**
   * Resume and Retry: the next run, with the skills, model and reasoning level
   * the composer shows for it, as a send of the draft would be.
   */
  async function resume() {
    if (resumeBlocked) return;
    await sendAction('resume', {
      prompt: t('outcome.resumePrompt'),
      ...skillChoice,
      ...composerOverrides(inherited, choice, effort),
    });
  }

  async function retry() {
    if (retryBlocked) return;
    await sendAction('retry', {
      prompt: job.prompt ?? '',
      ...skillChoice,
      ...composerOverrides(inherited, choice, effort),
    });
  }

  return {
    queue,
    outgoing,
    canWatchPr,
    watchPr,
    /** Ask the agent to continue the stopped run, and why it cannot now. */
    resume: { run: () => void resume(), blocked: resumeBlocked },
    /** Send the run's message again as the next run, and why it cannot now. */
    retry: { run: () => void retry(), blocked: retryBlocked },
    insertGoalCommand,
    applyGoalObjective,
    submitFollowUp,
    steerNow,
  };
}
