'use client';

import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { TakenBack } from '@/lib/api/serverReach';
import { useT } from '@/components/providers';
import type { Action } from '@/lib/useAction';
import type { useAttachments } from '../attachments/useAttachments';
import { alreadyArrivedText, messageModel } from '../composer/messageChoices';
import type { ModelChoice } from '../composer/modelSource';
import type { ComposerDraftStore } from '../composer/useComposerDraft';
import { useMessageSend } from '../composer/useMessageSend';
import type { PendingQueue } from '../composer/usePendingMessages';
import type { AgentJob } from '../types';
import { codeReviewFixPrompt } from './codeReview';

interface SideChatSendOptions {
  /** Held by the pane: Stop and the turns it follows show their failures on the same line. */
  action: Action<'draft' | 'fix'>;
  ready: boolean;
  status: string;
  current: AgentJob | null;
  unavailable: boolean;
  modelUnavailable: boolean;
  canFixReview: boolean;
  draft: ComposerDraftStore;
  box: RefObject<HTMLTextAreaElement | null>;
  /** What the draft says now. */
  text: string;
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
}

/** What a side chat sends: its draft, held until the side chat is ready, and a review's fix. */
export function useSideChatSend({
  action,
  ready,
  status,
  current,
  unavailable,
  modelUnavailable,
  canFixReview,
  draft,
  box,
  text,
  model,
  effort,
  attachments,
  queue,
  advance,
  reload,
  scroll,
}: SideChatSendOptions) {
  const t = useT();
  /** A message was sent before the side chat was ready; it goes once it is. */
  const [sendWhenReady, setSendWhenReady] = useState(false);
  // What disables Send also holds the message, rather than dropping it unsent.
  const sendBlocked = attachments.uploading || modelUnavailable;
  const {
    send: sendDraft,
    sendOwn,
    waiting,
  } = useMessageSend<'fix'>({
    action,
    threadId: current?.threadId ?? '',
    queue,
    draft,
    files: attachments,
    blocked: !ready || !current || unavailable || sendBlocked,
    compose: () => ({
      ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
      ...messageModel(model, effort),
    }),
    // Idle, the message is the side chat's next turn and the pane moves to it; busy, it waits
    // above the composer.
    onSent: ({ job }) => {
      if (!job) return;
      if (!advance(job)) {
        action.fail('sideChat.sentRestoreFailed');
        reload();
      }
      scroll.followLatest();
    },
    // An earlier send that had arrived is shown where it waits or runs. One taken back may have
    // arrived too, with only its answer lost.
    onFailed: (cause) => {
      const takenBack = cause instanceof TakenBack;
      if (takenBack || alreadyArrivedText(cause, t)) reload();
      if (takenBack) box.current?.focus();
    },
  });

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ready) {
      await sendDraft();
      return;
    }
    // Held, not refused: the effect below sends what the box holds once the side chat is ready.
    if (text.trim() && !unavailable) {
      action.clear();
      setSendWhenReady(true);
    }
  }

  // The render's own `sendDraft`, so the held message is the box's text and model as they are by
  // then.
  const latestSendDraft = useRef(sendDraft);
  latestSendDraft.current = sendDraft;
  const emptied = !text.trim();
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
  }, [emptied, ready, sendBlocked, sendWhenReady, status, unavailable]);

  async function fixReview() {
    if (!canFixReview || !current || modelUnavailable) return;
    const message = { prompt: codeReviewFixPrompt, skill_ids: [] };
    await sendOwn('fix', message, `review-fix-${current.id}`);
  }

  return { send, fixReview, sendWhenReady, waiting };
}
