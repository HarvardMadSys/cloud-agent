'use client';

import { useCallback, useEffect, useRef } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers';
import { listAllAgentThreadEvents } from '@/lib/api/agents';
import { failure, say, type TranslationKey } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import { isActiveJobState } from '../conversationJob';
import type { ComposerAction, ComposerActions } from '../goal/useGoalCommand';
import { toSessionLog } from '../trajectory/trajectory';
import type { AgentJob } from '../types';
import type { JobDetailPanels } from './useJobDetailPanels';
import type { useJobRunActions } from './useJobRunActions';

// The follow-up composer's commands that act on the task. Each does what a
// control on the page does, and says why it cannot when that control could
// not either: `/stop` is the Stop button, `/retry` a stopped run's Retry,
// `/fork` the task menu's Fork, `/diff` the Changes button, `/export` the
// task menu's Download task log, and `/model` opens the model picker.

/** Why `/stop` has nothing to stop, or null when it can stop the run. */
function stopBlocked(job: Pick<AgentJob, 'state'>, stopping: boolean): TranslationKey | null {
  if (!isActiveJobState(job.state)) return 'commands.stopIdle';
  return stopping ? 'commands.stopping' : null;
}

/**
 * Save the task log, as the task menu's Download task log does: every turn's
 * stored events, read from the server. A toast says it is downloading, since
 * the menu that asked has closed. Leaving the task drops the read.
 */
function useTaskLogExport(job: Pick<AgentJob, 'id' | 'threadId'>) {
  const t = useT();
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => download.current?.abort(), [job.threadId]);
  return useCallback(async () => {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    const progress = toast.loading(t('commands.exporting'));
    try {
      const events = await listAllAgentThreadEvents(job.id, { signal: controller.signal });
      saveFile(
        new Blob([toSessionLog(events)], { type: 'application/x-ndjson' }),
        `task-log-${job.threadId}.ndjson`,
      );
      toast.dismiss(progress);
    } catch (cause) {
      if (controller.signal.aborted) toast.dismiss(progress);
      else toast.error(say(t, failure(cause, 'taskActions.downloadLogFailed')), { id: progress });
    } finally {
      if (download.current === controller) download.current = null;
    }
  }, [job.id, job.threadId, t]);
}

/** The composer's commands that act on the task, but `/model`, which the composer adds. */
export function useJobCommandActions({
  job,
  runActions,
  retry,
  openWorkspace,
}: {
  job: AgentJob;
  runActions: Pick<
    ReturnType<typeof useJobRunActions>,
    'stop' | 'stopping' | 'forkFrom' | 'forkBlocked'
  >;
  /** A stopped run's Retry (`useFollowUpSend`). */
  retry: { run: () => void; blocked: TranslationKey | null };
  openWorkspace: JobDetailPanels['openWorkspace'];
}): ComposerActions {
  const t = useT();
  const exportLog = useTaskLogExport(job);
  const reason = (key: TranslationKey | null) => (key ? t(key) : null);
  return {
    stop: {
      run: () => void runActions.stop(),
      blocked: reason(stopBlocked(job, runActions.stopping)),
    },
    retry: { run: retry.run, blocked: reason(retry.blocked) },
    // The shown run, through the page's one Fork confirmation, with the
    // reason the task menu's Fork gives when it cannot.
    fork: { run: () => runActions.forkFrom(job.id), blocked: reason(runActions.forkBlocked) },
    diff: { run: () => openWorkspace('git') },
    export: { run: () => void exportLog() },
  };
}

/**
 * `/model`: open the composer's model picker, as a click on it would, or say
 * that there is no model to choose. `triggerRef` goes to the picker.
 */
export function useModelCommand(available: boolean): {
  action: ComposerAction;
  triggerRef: (element: HTMLButtonElement | null) => void;
} {
  const t = useT();
  const trigger = useRef<HTMLButtonElement | null>(null);
  const triggerRef = useCallback((element: HTMLButtonElement | null) => {
    trigger.current = element;
  }, []);
  return {
    triggerRef,
    action: {
      run: () => trigger.current?.click(),
      blocked: available ? null : t('commands.modelUnavailable'),
    },
  };
}
