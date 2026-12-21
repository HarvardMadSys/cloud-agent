'use client';

import {
  useCallback,
  type Dispatch,
  type FormEvent,
  type MutableRefObject,
  type SetStateAction,
} from 'react';

import { cancelAgentJob, type AgentJobApi } from '@/lib/api/agents';
import {
  submitThreadMessage,
  type ThreadMessageRequest,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import type { useAttachments } from '../attachments/useAttachments';
import { composerOverrides } from '../composer/ConversationComposer';
import type { ModelChoice } from '../composer/modelSource';
import type { PendingQueue } from '../composer/usePendingMessages';
import type { AgentJob } from '../types';
import { codeReviewFixPrompt } from './codeReview';
import { sideChatFailure } from './useSideChatSession';

interface SideChatSendOptions {
  ready: boolean;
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
  mounted: MutableRefObject<boolean>;
  setSubmitting: (submitting: boolean) => void;
  setStopping: (stopping: boolean) => void;
  setActionError: (error: string | null) => void;
}

/**
 * What the side chat sends and stops: the composer's message (`send`), the
 * fix for a completed code review (`fixReview`) and the running turn's stop
 * (`stop`). The state they set is declared in the component, before the
 * values they read.
 */
export function useSideChatSend({
  ready,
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
}: SideChatSendOptions) {
  const { reset: resetAttachments, whileSending: sendingAttachments } = attachments;

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready) {
      setActionError('sideChat.preparing');
      return;
    }
    if (!current || attachments.uploading) return;
    await sendMessage(
      {
        prompt: draft.trim(),
        ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
        ...composerOverrides(current, model, effort),
      },
      true,
    );
  }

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
        requestId
          ? submitThreadMessage(threadId, body, { requestId })
          : submitThreadMessage(threadId, body),
      );
      if (!mounted.current) return;
      showSent(result, clearDraft, sentDraft);
    } catch (cause) {
      if (mounted.current) {
        setActionError(sideChatFailure(cause, 'sideChat.sendFailed'));
      }
    } finally {
      submission.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  /** What the pane does once the service has a message `sendMessage` sent. */
  function showSent(result: ThreadMessageResultApi, clearDraft: boolean, sentDraft: string) {
    if (clearDraft) {
      // Typed while this message was on its way, the box holds the next one.
      setDraft((value) => (value === sentDraft ? '' : value));
      resetAttachments();
    }
    queue.apply(result);
    // Idle, the message is the side chat's next turn now and the pane moves
    // to it; busy, it waits above the composer and nothing moves.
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
      await cancelAgentJob(current.id);
      if (mounted.current) reload();
    } catch (cause) {
      stopRequested.current = false;
      if (mounted.current) {
        setStopping(false);
        setActionError(sideChatFailure(cause, 'sideChat.stopFailed'));
      }
    }
  }, [current, running, reload, stopRequested, setStopping, setActionError, mounted]);

  return { send, fixReview, stop };
}
