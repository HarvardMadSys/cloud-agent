'use client';

import { useCallback, useEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { APIError, failureText } from '@/lib/utils/errors';
import { chatSignIn } from '../composer/providedModels';
import type { PendingQueue } from '../composer/usePendingMessages';
import { hasLostContext, isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';
import type { OutcomeSignIn } from './RunOutcome';
import type { JobDetailPanels } from './useJobDetailPanels';

interface Resend {
  threadId: string;
  jobId: string;
  prompt: string;
}

/** The key of one failed message's send-again: asked again, it finds what the first made. */
export function signInResendRequestId(threadId: string, jobId: string): string {
  return `sign-in-again:v1:${threadId}:${jobId}`;
}

/**
 * What becomes of a failed turn's message once its owner signs in. It goes again by itself only as
 * the conversation's latest turn with nothing waiting, only when it is the owner's own words, and
 * only whole: a transcript page's bounded copy may be cut, and each upload belongs to the one
 * message it was attached to.
 */
function resendOf(job: AgentJob, queue: PendingQueue): OutcomeSignIn['resend'] {
  if (job.threadPreview) return 'manual';
  if (job.attachmentCount) return 'files';
  const latest = queue.loaded && queue.latestJobId === job.id && queue.messages.length === 0;
  return latest && !job.goalTurn && job.prompt?.trim() ? 'auto' : 'manual';
}

/**
 * The one-click sign-in on a turn that failed because its agent was not signed in to its owner's
 * own subscription. It opens the Terminal tab with the agent's own login running; once that
 * succeeds, the failed message goes again as the next turn, if nothing has come after it.
 */
export function useSignInAgain({
  job,
  config,
  queue,
  panels,
  onError,
}: {
  job: AgentJob;
  config: AgentConfigApi | null;
  queue: PendingQueue;
  panels: Pick<JobDetailPanels, 'requestSignIn'>;
  onError: (message: string) => void;
}): { outcome: OutcomeSignIn | undefined; signedIn: () => void } {
  const t = useT();
  // Armed by the card's button. It outlives a login that fails, so a later sign-in that succeeds
  // still sends the message.
  const resend = useRef<Resend | null>(null);
  const latest = useRef({ threadId: job.threadId, queue, onError, t });
  latest.current = { threadId: job.threadId, queue, onError, t };
  // A sign-in started in one conversation sends nothing in another, nor a message that is no longer
  // the latest turn.
  useEffect(() => {
    resend.current = null;
  }, [job.threadId]);
  useEffect(() => {
    if (resend.current && queue.latestJobId && queue.latestJobId !== resend.current.jobId) {
      resend.current = null;
    }
  }, [queue.latestJobId]);

  const signedIn = useCallback(() => {
    const pending = resend.current;
    resend.current = null;
    if (pending && pending.threadId === latest.current.threadId) void sendAgain(pending, latest);
  }, []);

  const target = chatSignIn(config, job.modelConnectionId, job.runtime);
  const offered =
    Boolean(target) &&
    job.state === 'failed' &&
    job.failureCause === 'subscription_sign_in_required' &&
    !job.archivedAt &&
    !hasLostContext(job);
  const kind = offered ? resendOf(job, queue) : 'manual';
  const onSignIn = () => {
    resend.current =
      kind === 'auto' ? { threadId: job.threadId, jobId: job.id, prompt: job.prompt ?? '' } : null;
    panels.requestSignIn();
  };
  useSignInFirst(job, offered && kind === 'auto', onSignIn);
  if (!target || !offered) return { outcome: undefined, signedIn };
  const outcome: OutcomeSignIn = {
    agent: target.agent,
    account: target.account,
    resend: kind,
    onSignIn,
  };
  return { outcome, signedIn };
}

/**
 * Opens the sign-in at once for a turn this page watched start. Once per turn, and never for one
 * that had already ended when the page opened it.
 */
function useSignInFirst(job: AgentJob, ready: boolean, start: () => void): void {
  const watched = useRef(new Set<string>());
  const started = useRef(new Set<string>());
  const latestStart = useRef(start);
  latestStart.current = start;
  if (isActiveJobState(job.state)) watched.current.add(job.id);
  useEffect(() => {
    if (!ready || !watched.current.has(job.id) || started.current.has(job.id)) return;
    started.current.add(job.id);
    latestStart.current();
  }, [ready, job.id]);
}

/**
 * Idle-only and bound to the failed turn: the server refuses it if any turn or waiting message has
 * come since.
 */
async function sendAgain(
  pending: Resend,
  latest: {
    current: {
      threadId: string;
      queue: PendingQueue;
      onError: (message: string) => void;
      t: ReturnType<typeof useT>;
    };
  },
): Promise<void> {
  try {
    const result = await submitThreadMessage(
      pending.threadId,
      { prompt: pending.prompt, require_idle: true, expected_latest_job_id: pending.jobId },
      { requestId: signInResendRequestId(pending.threadId, pending.jobId) },
    );
    if (latest.current.threadId === pending.threadId) latest.current.queue.apply(result);
  } catch (cause: unknown) {
    const { threadId, queue, onError, t } = latest.current;
    if (threadId !== pending.threadId) return;
    if (cause instanceof APIError && cause.code === 'conversation_changed') {
      void queue.refresh();
      onError(t('subscription.resendChanged'));
      return;
    }
    onError(failureText(cause, t('subscription.resendFailed')));
  }
}
