'use client';

import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import { useT } from '@/components/providers';
import { cancelAgentJob, forkAgentJob, restoreAgentJob } from '@/lib/api/agents';
import { failure, say } from '@/lib/i18n/translate';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { hasLostContext } from '../conversationJob';
import type { AgentJob } from '../types';
import { isEmptyMessageBoxEscape } from './escapeStopsRun';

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
  const isActive = job.state === 'running' || job.state === 'queued';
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
  const [restoring, setRestoring] = useState(false);
  useEffect(() => {
    stopRequestedRef.current = false;
    setStopping(false);
    forkRequestedRef.current = false;
    setForking(false);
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
        event.key !== 'Escape' ||
        event.repeat ||
        event.defaultPrevented ||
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
  async function forkFrom(anchorJobId: string, draft?: string) {
    if (forkRequestedRef.current || isArchived) return;
    if (
      job.workspaceShared &&
      typeof globalThis.confirm === 'function' &&
      !globalThis.confirm(t('conversationPage.forkSharedConfirm'))
    ) {
      return;
    }
    forkRequestedRef.current = true;
    const generation = forkGenerationRef.current;
    setForking(true);
    onError(null);
    try {
      const fork = await forkAgentJob(anchorJobId);
      if (draft) {
        try {
          sessionStorage.setItem(`agent-rewind-draft-${fork.id}`, draft);
        } catch {
          // Blocked storage only loses the prefill, never the native fork.
        }
      }
      if (forkGenerationRef.current !== generation) return;
      toast.success(t('conversationPage.forked'));
      router.push(`/${fork.id}`);
      // Keep the source mutation guard closed until the child job actually
      // replaces it. App Router intentionally leaves this component showing
      // the source while the dynamic route loads; reopening here permits a
      // second click with a newly cleared idempotency key.
    } catch (cause: unknown) {
      if (forkGenerationRef.current !== generation) return;
      forkRequestedRef.current = false;
      onError(say(t, failure(cause, 'conversationPage.forkFailed')));
      setForking(false);
    }
  }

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
    restoring,
    stop,
    forkFrom,
    unarchive,
    canForkWorkspace,
    canForkCurrent,
    canReview,
  };
}
