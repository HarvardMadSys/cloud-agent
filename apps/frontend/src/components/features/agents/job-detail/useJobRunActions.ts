'use client';

import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { useT } from '@/components/providers';
import { cancelAgentJob, forkAgentJob, restoreAgentJob } from '@/lib/api/agents';
import { failure, say } from '@/lib/i18n/translate';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { updateStoredComposerDraft } from '../composer/useComposerDraft';
import { hasLostContext, isActiveJobState } from '../conversationJob';
import type { ForkPhase } from '../fork/ForkActionButton';
import { forkBlockedReason, messageForkBlocked } from '../fork/forkAvailability';
import type { ForkKind } from '../fork/ForkConfirmDialog';
import { showForkProgress, showForkReady } from '../fork/forkToast';
import { useGoToTask } from '../taskMove';
import type { AgentJob } from '../types';
import { isEmptyMessageBoxEscape } from './escapeStopsRun';

/** A Fork or an Edit & rewind waiting for the owner to confirm it. */
interface ForkRequest {
  anchorJobId: string;
  /** Edit & rewind's message, for the new task's message box. */
  draft?: string;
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
  const goToTask = useGoToTask();
  const t = useT();
  const isActive = isActiveJobState(job.state);
  const isArchived = Boolean(job.archivedAt);
  const contextLost = hasLostContext(job);
  // The server's record of the Stop, so the run reads as stopping after a reload too.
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
      // A pending Fork belongs to the page and account that initiated it: its completion must not
      // navigate away from the user's next conversation.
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
        // A field keeps its Escape, except the empty message box, where the key has nothing to
        // edit.
        (target?.closest(KEYBOARD_INPUT_SELECTOR) && !isEmptyMessageBoxEscape(event)) ||
        // The open mobile task list hides the conversation: Escape must not stop a run the owner
        // cannot see.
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

  // Fork creates a second native session in this chat's shared workspace. This only asks for the
  // confirmation.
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
      const fork = await (draft === undefined
        ? forkAgentJob(anchorJobId)
        : forkAgentJob(anchorJobId, { rewind: true }));
      // Edit & rewind's message waits in the new task's message box, as its saved draft.
      if (draft !== undefined && userId) {
        updateStoredComposerDraft(userId, fork.thread_id, () => draft);
      }
      // The sidebar lists the new task now, whether or not pushes flow.
      announceAgentSessionsChanged({ threadIds: [fork.thread_id] });
      const to = {
        jobId: fork.id,
        threadId: fork.thread_id,
        title: fork.title ?? job.title,
        repo: fork.repo,
      };
      showForkReady(progress, to, t);
      if (forkGenerationRef.current !== generation) return;
      goToTask(to);
      // The guard stays closed until the child job replaces the source: reopening here permits a
      // second click with a newly cleared idempotency key while the child is on its way.
    } catch (cause: unknown) {
      // A lost response can hide a fork the server made: have the task list read again.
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
    /** Why the task menu's Fork cannot fork the shown turn, or null. */
    forkBlocked: forkBlockedReason(job, forking),
    /** Why the messages' Fork from here and Edit & rewind cannot fork now, or null. */
    messageForkBlocked: messageForkBlocked(job),
    canReview,
  };
}
