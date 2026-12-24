'use client';

import {
  useCallback,
  useEffect,
  useRef,
  type Dispatch,
  type FormEvent,
  type MutableRefObject,
  type SetStateAction,
} from 'react';

import { useT } from '@/components/providers';
import { cancelAgentJob, type AgentJobApi } from '@/lib/api/agents';
import {
  submitThreadMessage,
  type ThreadMessageRequest,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import type { useAttachments } from '../attachments/useAttachments';
import { alreadyArrivedText, messageModel } from '../composer/messageChoices';
import type { ModelChoice } from '../composer/modelSource';
import type { PendingQueue } from '../composer/usePendingMessages';
import type { AgentJob } from '../types';
import { codeReviewFixPrompt } from './codeReview';
import { sayIfTooLate } from './stopTooLate';
import { sideChatFailure } from './useSideChatSession';

interface SideChatSendOptions {
  ready: boolean;
  status: string;
  current: AgentJob | null;
  session: { threadId?: string } | null;
  unavailable: boolean;
  modelUnavailable: boolean;
  running: boolean;
  canFixReview: boolean;
  draft: string;
  setDraft: Dispatch<SetStateAction<string>>;
  model: ModelChoice;
  effort: string;
  attachments: Pick<
    ReturnType<typeof useAttachments>,
    'ids' | 'uploading' | 'reset' | 'whileSending'
  >;
  queue: Pick<PendingQueue, 'apply'>;
  advance: (job: AgentJobApi) => boolean;
  reload: () => void;
  scroll: { followLatest: () => void };
  /** Set while a message is on its way, so a second one waits. */
  submission: MutableRefObject<boolean>;
  /** Set once a stop is asked for, until the turn stops or the request fails. */
  stopRequested: MutableRefObject<boolean>;
  mounted: { readonly current: boolean };
  setSubmitting: (submitting: boolean) => void;
  setStopping: (stopping: boolean) => void;
  setActionError: (error: string | null) => void;
  /** A message was sent before the side chat was ready; it goes once it is. */
  sendWhenReady: boolean;
  setSendWhenReady: (held: boolean) => void;
}

export function useSideChatSend({
  ready,
  status,
  current,
  session,
  unavailable,
  modelUnavailable,
  running,
  canFixReview,
  draft,
  setDraft,
  model,
  effort,
  attachments,
  queue,
  advance,
  reload,
  scroll,
  submission,
  stopRequested,
  mounted,
  setSubmitting,
  setStopping,
  setActionError,
  sendWhenReady,
  setSendWhenReady,
}: SideChatSendOptions) {
  const t = useT();
  const { reset: resetAttachments, whileSending: sendingAttachments } = attachments;

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready) {
      // Held, not refused: the effect below sends what the box holds once the side chat is ready.
      if (draft.trim() && !unavailable) {
        setActionError(null);
        setSendWhenReady(true);
      }
      return;
    }
    await sendDraft();
  }

  async function sendDraft() {
    if (!current || attachments.uploading) return;
    await sendMessage(
      {
        prompt: draft.trim(),
        ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
        ...messageModel(model, effort),
      },
      true,
    );
  }

  // The render's own `sendDraft`, so the held message is the box's text and model as they are by
  // then.
  const latestSendDraft = useRef(sendDraft);
  latestSendDraft.current = sendDraft;
  const emptied = !draft.trim();
  // What disables Send also holds the message, rather than dropping it unsent.
  const sendBlocked = attachments.uploading || modelUnavailable;
  useEffect(() => {
    if (!sendWhenReady) return;
    // The side chat could not open, or the message was taken back: nothing waits.
    if (status === 'error' || unavailable || emptied) {
      setSendWhenReady(false);
      return;
    }
    if (!ready || sendBlocked) return;
    setSendWhenReady(false);
    void latestSendDraft.current();
  }, [emptied, ready, sendBlocked, sendWhenReady, setSendWhenReady, status, unavailable]);

  async function fixReview() {
    if (!canFixReview || !current) return;
    await sendMessage(
      { prompt: codeReviewFixPrompt, skill_ids: [] },
      false,
      `review-fix-${current.id}`,
    );
  }

  async function sendMessage(body: ThreadMessageRequest, clearDraft: boolean, requestId?: string) {
    if (!ready) {
      setActionError('sideChat.preparing');
      return;
    }
    const threadId = current?.threadId ?? session?.threadId;
    if (
      !current ||
      !threadId ||
      !body.prompt ||
      unavailable ||
      modelUnavailable ||
      submission.current
    )
      return;
    submission.current = true;
    setSubmitting(true);
    setActionError(null);
    const sentDraft = draft;
    try {
      const result = await sendingAttachments(
        submitThreadMessage(threadId, body, ...(requestId ? [{ requestId }] : [])),
      );
      if (!mounted.current) return;
      showSent(result, clearDraft, sentDraft);
    } catch (cause) {
      if (mounted.current) {
        showUnsent(cause);
      }
    } finally {
      submission.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  /** An earlier send that had arrived is shown where it waits or runs. */
  function showUnsent(cause: unknown) {
    const arrived = alreadyArrivedText(cause, t);
    if (arrived) reload();
    setActionError(arrived ?? sideChatFailure(cause, 'sideChat.sendFailed'));
  }

  function showSent(result: ThreadMessageResultApi, clearDraft: boolean, sentDraft: string) {
    if (clearDraft) {
      // Typed while this message was on its way, the box holds the next one.
      setDraft((value) => (value === sentDraft ? '' : value));
      resetAttachments();
    }
    queue.apply(result);
    // Idle, the message is the side chat's next turn and the pane moves to it; busy, it waits
    // above the composer.
    if (result.job) {
      if (!advance(result.job)) {
        setActionError('sideChat.sentRestoreFailed');
        reload();
      }
      scroll.followLatest();
    }
  }

  const stop = useCallback(async () => {
    if (!current || !running || stopRequested.current) return;
    stopRequested.current = true;
    setStopping(true);
    setActionError(null);
    try {
      const answer = await cancelAgentJob(current.id);
      if (!mounted.current) return;
      sayIfTooLate(answer, t);
      reload();
    } catch (cause) {
      stopRequested.current = false;
      if (mounted.current) {
        setStopping(false);
        setActionError(sideChatFailure(cause, 'sideChat.stopFailed'));
      }
    }
  }, [current, running, reload, stopRequested, setStopping, setActionError, mounted, t]);

  return { send, fixReview, stop };
}
