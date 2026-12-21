'use client';

import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { useT } from '@/components/providers';
import { cancelAgentJob, forkAgentJob, restoreAgentJob } from '@/lib/api/agents';
import { failure, say } from '@/lib/i18n/translate';
import { useRouter } from 'next/navigation';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { AgentJobApi } from '@/lib/api/agents';
import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { updateStoredComposerDraft } from '../composer/useComposerDraft';
import { hasLostContext, isActiveJobState } from '../conversationJob';
import type { ForkPhase } from '../fork/ForkActionButton';
import { forkBlockedReason, messageForkBlocked } from '../fork/forkAvailability';
import type { ForkKind } from '../fork/ForkConfirmDialog';
import { showForkProgress, showForkReady } from '../fork/forkToast';
import type { AgentJob } from '../types';
import { isEmptyMessageBoxEscape } from './escapeStopsRun';

/** A Fork or an Edit & rewind waiting for the owner to confirm it. */
interface ForkRequest {
  anchorJobId: string;
  /** Edit & rewind's message, for the new task's message box. */
  draft?: string;
}

/**
 * Put Edit & rewind's message in the new task's message box. It is the new
 * conversation's saved draft, so it is there however the owner opens the task
 * and after a reload. A page with no signed-in account keeps no drafts, so it
 * also leaves a one-shot copy for the child's page in this tab.
 */
function keepRewindDraft(fork: AgentJobApi, draft: string, userId: string | undefined) {
  if (userId && fork.thread_id) updateStoredComposerDraft(userId, fork.thread_id, () => draft);
  try {
    sessionStorage.setItem(`agent-rewind-draft-${fork.id}`, draft);
  } catch {
    // Blocked storage only loses the prefill, never the native fork.
  }
}

/** Turn lifecycle mutations, including their duplicate-request guards and shortcuts. */
export function useJobRunActions({
  job,
  userId,
  onReload,
  onError,
}: {
  job: AgentJob;
  userId?: string;
  onReload?: () => void;
  onError: (error: string | null) => void;
}) {
  const router = useRouter();
  const t = useT();
  const isActive = isActiveJobState(job.state);
  const isArchived = Boolean(job.archivedAt);
  const contextLost = hasLostContext(job);
  // The server's record of the Stop, so the run reads as stopping after a
  // reload or a visit to another chat, until the turn has actually ended.
  const stopRequested = isActive && Boolean(job.cancelRequested);
  const stopRequestedRef = useRef(false);
  const forkRequestedRef = useRef(false);
  const forkGenerationRef = useRef(0);
  const [stopping, setStopping] = useState(false);
  const [forking, setForking] = useState(false);
  const [forkRequest, setForkRequest] = useState<ForkRequest | null>(null);
  const [restoring, setRestoring] = useState(false);
  useEffect(() => {
    stopRequestedRef.current = false;
    setStopping(false);
    forkRequestedRef.current = false;
    setForking(false);
    setForkRequest(null);
    return () => {
      // A pending Fork belongs to the page/account that initiated it. Its
      // completion must not navigate away from the user's next conversation.
      forkGenerationRef.current += 1;
    };
  }, [job.id, userId]);

  useEffect(() => {
    if (!isActive) {
      stopRequestedRef.current = false;
      setStopping(false);
    }
  }, [isActive]);

  const stop = useCallback(async () => {
    if (stopRequestedRef.current || stopRequested) return;
    stopRequestedRef.current = true;
    setStopping(true);
    onError(null);
    try {
      await cancelAgentJob(job.id);
      onReload?.();
    } catch (cause: unknown) {
      stopRequestedRef.current = false;
      setStopping(false);
      onError(say(t, failure(cause, 'conversationPage.stopFailed')));
    }
  }, [job.id, onReload, onError, stopRequested, t]);

  useEffect(() => {
    if (!isActive || stopRequested) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (
        !isFreshEscape(event) ||
        // A field keeps its Escape, except the empty message box: there the
        // key has nothing to edit, and the Stop button's hint names it.
        (target?.closest(KEYBOARD_INPUT_SELECTOR) && !isEmptyMessageBoxEscape(event)) ||
        // The open mobile task list hides the conversation, and Escape closes
        // the list. It must not also stop a run the owner cannot see.
        document.getElementById('agents-workspace')?.hidden
      ) {
        return;
      }
      event.preventDefault();
      void stop();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isActive, stop, stopRequested]);

  // Fork creates a second native session in this chat's shared workspace and
  // navigates to its copied display history; draft prefills Edit & rewind.
  // Asking opens the confirmation (`forkRequest`); only confirming creates it.
  function forkFrom(anchorJobId: string, draft?: string) {
    if (forkRequestedRef.current || isArchived) return;
    setForkRequest({ anchorJobId, draft });
  }

  async function createFork({ anchorJobId, draft }: ForkRequest) {
    if (forkRequestedRef.current) return;
    forkRequestedRef.current = true;
    const generation = forkGenerationRef.current;
    setForking(true);
    onError(null);
    const progress = showForkProgress(t);
    try {
      const fork = await forkAgentJob(anchorJobId);
      if (draft !== undefined) keepRewindDraft(fork, draft, userId);
      // The sidebar lists the new task now, whether or not the change stream
      // is flowing to tell it.
      announceAgentSessionsChanged({ threadIds: [fork.thread_id] });
      showForkReady(progress, fork.id, t);
      if (forkGenerationRef.current !== generation) return;
      router.push(`/${fork.id}`);
      // Keep the source mutation guard closed until the child job actually
      // replaces it. App Router intentionally leaves this component showing
      // the source while the dynamic route loads; reopening here permits a
      // second click with a newly cleared idempotency key.
    } catch (cause: unknown) {
      // A response lost on the way back can hide a fork the server made: the
      // task list reads again, so such a fork shows without a reload.
      announceAgentSessionsChanged({ threadIds: [] });
      const reason = say(t, failure(cause, 'conversationPage.forkFailed'));
      // Left meanwhile: the page that would show the error is gone.
      if (forkGenerationRef.current !== generation) {
        toast.error(reason, { id: progress });
        return;
      }
      toast.dismiss(progress);
      forkRequestedRef.current = false;
      onError(reason);
      setForking(false);
    }
  }

  const forkDialog = forkRequest && {
    kind: (forkRequest.draft === undefined ? 'fork' : 'rewind') as ForkKind,
    confirm: () => {
      setForkRequest(null);
      void createFork(forkRequest);
    },
    cancel: () => setForkRequest(null),
  };
  const forkPhase: ForkPhase = forking ? 'creating' : forkRequest ? 'confirming' : 'idle';

  async function unarchive() {
    if (restoring) return;
    setRestoring(true);
    onError(null);
    try {
      await restoreAgentJob(job.id);
      onReload?.();
    } catch (cause: unknown) {
      onError(say(t, failure(cause, 'sessionArchive.restoreFailed')));
    } finally {
      setRestoring(false);
    }
  }

  const canForkWorkspace = Boolean(
    job.sandboxId && job.workspaceShared && !isActive && !isArchived,
  );
  const canForkCurrent = Boolean(canForkWorkspace && job.nativeForkAvailable);
  const canReview = Boolean(userId && canForkCurrent && !contextLost);
  return {
    stopping: stopping || stopRequested,
    forking,
    forkPhase,
    forkDialog,
    restoring,
    stop,
    forkFrom,
    unarchive,
    /** Why the task menu's Fork cannot fork the shown turn, or null when it can. */
    forkBlocked: forkBlockedReason(job, forking),
    /** Why the messages' Fork from here and Edit & rewind cannot fork now, or null. */
    messageForkBlocked: messageForkBlocked(job),
    canReview,
  };
}
