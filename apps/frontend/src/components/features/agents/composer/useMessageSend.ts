'use client';

import { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers/LocaleProvider';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import {
  submitThreadMessage,
  type ThreadMessageRequest,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import { sendOnceReached, TakenBack } from '@/lib/api/serverReach';
import type { Action } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import type { useAttachments } from '../attachments/useAttachments';
import type { ComposerDraftSnapshot, ComposerDraftStore } from './useComposerDraft';
import type { PendingQueue } from './usePendingMessages';

/** A draft that waits for the server to be back; not while it is on its way. */
export interface WaitingSend {
  /** Puts it back in the box. */
  takeBack: () => void;
}

/** Sends that wait for the server to be back, one at a time, while the reader is here. */
function useWaitingSend() {
  const mounted = useMountedRef();
  const [waiting, setWaiting] = useState<WaitingSend | null>(null);
  const latest = useRef<AbortController | null>(null);
  // Storage keeps the text, which is in the box when the reader comes back.
  useEffect(() => () => latest.current?.abort(), []);
  function reach<T>(send: () => Promise<T>): Promise<T> {
    const back = new AbortController();
    latest.current = back;
    const show = (value: WaitingSend | null) => {
      if (mounted.current) setWaiting(value);
    };
    const request = sendOnceReached(send, {
      onWaiting: (waits) => show(waits ? { takeBack: () => back.abort() } : null),
      takenBack: back.signal,
    });
    const over = () => show(null);
    request.then(over, over);
    return request;
  }
  return { waiting, reach };
}

/** What goes with a message's text, or null when it is not to go after all. */
type Rest = Omit<ThreadMessageRequest, 'prompt'> | null;

interface MessageSendOptions<Own extends string> {
  /** Held by the page: Stop and forks show their failures on the same line. */
  action: Action<'draft' | Own>;
  threadId: string;
  queue: Pick<PendingQueue, 'apply'>;
  draft: Pick<ComposerDraftStore, 'capture' | 'acknowledge' | 'restore'>;
  files: Pick<ReturnType<typeof useAttachments>, 'whileSending' | 'reset'>;
  /** The draft may not go now. */
  blocked: boolean;
  /** With nothing to look up, the request goes in the tick of the press. */
  compose: () => Rest | Promise<Rest>;
  /** The draft is on its way. */
  onStart?: (sent: ComposerDraftSnapshot) => void;
  /** It went, and the reader is still here. */
  onSent?: (result: ThreadMessageResultApi, name: 'draft' | Own) => void;
  /** It did not, or was taken back. `message` is what was sent, if it came to that. */
  onFailed?: (cause: unknown, name: 'draft' | Own, message: ThreadMessageRequest | null) => void;
}

/**
 * What a chat sends, one message at a time: the draft with its files, or a message of the page's
 * own, which leaves both alone.
 */
export function useMessageSend<Own extends string = never>({
  action,
  threadId,
  queue,
  draft,
  files,
  blocked,
  compose,
  onStart,
  onSent,
  onFailed,
}: MessageSendOptions<Own>) {
  const t = useT();
  const mounted = useMountedRef();
  const { waiting, reach } = useWaitingSend();

  async function deliver(
    name: 'draft' | Own,
    prompt: string,
    compose: () => Rest | Promise<Rest>,
    { sent, requestId }: { sent?: ComposerDraftSnapshot; requestId?: string },
  ): Promise<ThreadMessageResultApi | null> {
    let answer: ThreadMessageResultApi | null = null;
    await action.run(async () => {
      let body: ThreadMessageRequest | null = null;
      let result: ThreadMessageResultApi;
      try {
        const composed = compose();
        const rest = composed instanceof Promise ? await composed : composed;
        if (!rest) return;
        body = { prompt, ...rest };
        const message = body;
        if (sent) {
          // One key goes with all tries of a draft, so the server takes it once.
          const request = reach(() => submitThreadMessage(threadId, message));
          onStart?.(sent);
          result = await files.whileSending(request);
        } else {
          result = await submitThreadMessage(threadId, message, { requestId });
        }
      } catch (cause) {
        if (sent) draft.restore(sent);
        const takenBack = cause instanceof TakenBack;
        if (mounted.current) onFailed?.(cause, name, body);
        // The reader left while it waited, and would take it as sent. The files go with the page.
        else if (takenBack && draft.capture().value)
          toast(t(body?.attachment_ids ? 'transcript.leftWithoutFiles' : 'transcript.leftUnsent'));
        if (takenBack) return;
        throw cause;
      }
      // Also once the reader has left: storage would bring the text back.
      if (sent) draft.acknowledge(sent);
      if (!mounted.current) {
        // A page opened since may have read the conversation before the message was in it.
        announceAgentSessionsChanged({ threadIds: [threadId] });
        return;
      }
      queue.apply(result);
      if (sent) files.reset();
      onSent?.(result, name);
      answer = result;
    }, name);
    return answer;
  }

  /**
   * Sends the draft, unless `instead` says that it was a command, which guards itself against a
   * second press. The answer, or null if nothing went or the reader has left.
   */
  async function send(instead?: () => Promise<boolean>): Promise<ThreadMessageResultApi | null> {
    if (blocked || action.busy || !draft.capture().value.trim()) return null;
    action.clear();
    // Nothing is out yet, so a command such as `/retry` can send its own message.
    if (instead && (await instead())) return null;
    // What was typed meanwhile goes too.
    const sent = draft.capture();
    const prompt = sent.value.trim();
    if (!prompt) return null;
    return deliver('draft', prompt, compose, { sent });
  }

  const sendOwn = (name: Own, { prompt, ...rest }: ThreadMessageRequest, requestId: string) =>
    deliver(name, prompt, () => rest, { requestId });

  return { send, sendOwn, waiting };
}
