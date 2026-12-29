'use client';

import { useCallback, useEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { useMountedRef } from '@/lib/useMountedRef';
import { APIError, failureText } from '@/lib/utils/errors';
import { signInRefusal } from '../adapt/jobState';
import { chatSignIn } from '@/components/features/agents/models/providedModels';
import type { PendingQueue } from '../composer/usePendingMessages';
import { hasLostContext, isActiveJobState } from '../conversationJob';
import { runWaitsForSignIn } from '../runState';
import type { AgentJob } from '../types';
import type { OutcomeSignIn } from './RunOutcome';
import type { JobDetailPanels } from './useJobDetailPanels';

interface Resend {
  threadId: string;
  jobId: string;
  prompt: string;
  /** When the login succeeded, if the page still showed the turn waiting for it. */
  signedInAt?: number;
}

/** How long after a login a turn's end can be from before it: the page hears of an end late. */
const LATE_END_MS = 30_000;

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

/** Whether the turn ended because its agent was not signed in. */
function endedSignedOut(job: AgentJob): boolean {
  return job.state === 'failed' && job.failureCause === 'subscription_sign_in_required';
}

/**
 * The one-click sign-in on a turn whose agent is not signed in to its owner's own subscription. It
 * opens the Terminal tab with the agent's own login running. A turn that waits for the sign-in then
 * goes on by itself; the message of one that ended without it goes again as the next turn, if
 * nothing has come after it.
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
  const mounted = useMountedRef();
  // Armed by the card's button. It outlives a login that fails, so a later sign-in that succeeds
  // still sends the message, and a turn that stops waiting before its owner has signed in.
  const resend = useRef<Resend | null>(null);
  const latest = useRef({ job, queue, onError, t });
  latest.current = { job, queue, onError, t };
  // A message that is no longer the latest turn is not sent.
  useEffect(() => {
    if (resend.current && queue.latestJobId && queue.latestJobId !== resend.current.jobId) {
      resend.current = null;
    }
  }, [queue.latestJobId]);

  const signedIn = useCallback(() => {
    const { job: shown } = latest.current;
    // The turn takes the sign-in itself, unless it had ended by then or finds its agent still
    // signed out.
    if (isActiveJobState(shown.state)) {
      if (resend.current && shown.signInWait) resend.current.signedInAt = Date.now();
      return;
    }
    const pending = resend.current;
    resend.current = null;
    if (pending?.jobId === shown.id && endedSignedOut(shown))
      void sendAgain(pending, latest, mounted);
  }, [mounted]);

  // The login ended just as the turn stopped waiting, which the page heard of only now.
  const { signInWait } = job;
  const active = isActiveJobState(job.state);
  const signedOut = endedSignedOut(job);
  useEffect(() => {
    const at = resend.current?.signedInAt;
    if (!resend.current || at === undefined || (active && signInWait)) return;
    // The turn went on with that login, or this is the one end it answers for.
    resend.current.signedInAt = undefined;
    if (signedOut && Date.now() - at < LATE_END_MS) signedIn();
  }, [active, signInWait, signedOut, signedIn]);

  const target = chatSignIn(config, job.modelConnectionId, job.runtime);
  const waiting = runWaitsForSignIn(job) && !job.cancelRequested;
  const offered =
    Boolean(target) && (waiting || (signedOut && !hasLostContext(job))) && !job.archivedAt;
  const kind = offered ? resendOf(job, queue) : 'manual';
  const onSignIn = () => {
    resend.current =
      kind === 'auto' ? { threadId: job.threadId, jobId: job.id, prompt: job.prompt ?? '' } : null;
    panels.requestSignIn();
  };
  // A refused sign-in that may be good is left to the button.
  const needed = !signInRefusal(job.stateNote)?.mayPass;
  useSignInFirst(job, offered && (waiting || (needed && kind === 'auto')), onSignIn);
  if (!target || !offered) return { outcome: undefined, signedIn };
  const outcome: OutcomeSignIn = {
    agent: target.agent,
    account: target.account,
    resend: kind,
    ...(waiting ? { waiting } : {}),
    onSignIn,
  };
  return { outcome, signedIn };
}

/**
 * Opens the sign-in at once for a turn this page watched start. Once per turn, and never for one
 * that already waited for it or had ended when the page opened it: a sign-in may be open there.
 */
function useSignInFirst(job: AgentJob, ready: boolean, start: () => void): void {
  const watched = useRef(new Set<string>());
  const started = useRef(new Set<string>());
  const latestStart = useRef(start);
  latestStart.current = start;
  if (isActiveJobState(job.state) && !job.signInWait) watched.current.add(job.id);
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
      queue: PendingQueue;
      onError: (message: string) => void;
      t: ReturnType<typeof useT>;
    };
  },
  mounted: { readonly current: boolean },
): Promise<void> {
  try {
    const result = await submitThreadMessage(
      pending.threadId,
      { prompt: pending.prompt, require_idle: true, expected_latest_job_id: pending.jobId },
      { requestId: signInResendRequestId(pending.threadId, pending.jobId) },
    );
    if (mounted.current) latest.current.queue.apply(result);
    // A page opened since may have read the conversation before the message was in it.
    else announceAgentSessionsChanged({ threadIds: [pending.threadId] });
  } catch (cause: unknown) {
    const { queue, onError, t } = latest.current;
    if (cause instanceof APIError && cause.code === 'conversation_changed') {
      void queue.refresh();
      onError(t('subscription.resendChanged'));
      return;
    }
    onError(failureText(cause, t('subscription.resendFailed')));
  }
}
