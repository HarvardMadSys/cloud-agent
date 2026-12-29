'use client';

import { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers';
import {
  listAllAgentThreadEvents,
  pinAgentJob,
  renameAgentJob,
  unpinAgentJob,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { saveTaskLog } from '../trajectory/taskLog';
import type { AgentJob } from '../types';

const ACTION_FAILED = {
  rename: 'taskActions.renameFailed',
  pin: 'taskActions.pinFailed',
} as const;

/**
 * Renaming, pinning and saving the log of a task, for the header's menu and a phone's sheet. What
 * uses it is mounted for as long as the task is shown: another task's is a new one.
 */
export function useTaskActions({
  job,
  open,
  onRename,
  onDone,
}: {
  job: AgentJob;
  /** Whether the menu or the sheet shows, which then says what failed. */
  open: boolean;
  onRename: (title: string) => void;
  /** One of them is over, so what offered it can close. */
  onDone: () => void;
}) {
  const t = useT();
  const openRef = useRef(open);
  openRef.current = open;
  const [pinned, setPinned] = useState(Boolean(job.pinnedAt));
  const [downloading, setDownloading] = useState(false);
  // A failed download is told by `fail`, without a key.
  const {
    busy: pending,
    error,
    run,
    fail,
    clear,
  } = useAction<'rename' | 'pin'>((cause, key) =>
    say(t, failure(cause, key === true ? 'taskActions.downloadLogFailed' : ACTION_FAILED[key])),
  );
  const download = useRef<AbortController | null>(null);

  // Opening another conversation remounts this: an unfinished read must not save a file the
  // reader has stopped waiting for.
  useEffect(() => () => download.current?.abort(), []);

  useEffect(() => setPinned(Boolean(job.pinnedAt)), [job.pinnedAt]);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        if (!change.threadIds.includes(job.threadId)) return;
        if (change.pinnedAt !== undefined) setPinned(Boolean(change.pinnedAt));
      }),
    [job.threadId, job.id],
  );

  async function saveTitle(title: string) {
    const result = await renameAgentJob(job.id, title.trim());
    onRename(result.title);
    onDone();
  }

  async function togglePin() {
    const result = await (pinned ? unpinAgentJob(job.id) : pinAgentJob(job.id));
    setPinned(result.pinned);
    onDone();
  }

  /**
   * Read from the server, not this page, so the file holds the whole thread whatever the page has
   * loaded.
   */
  async function downloadLog() {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    setDownloading(true);
    clear();
    try {
      const events = await listAllAgentThreadEvents(job.id, { signal: controller.signal });
      saveTaskLog(events, `task-log-${job.threadId}.ndjson`, t);
      // Dismissed while the log was read: focus stays where the owner moved it.
      if (openRef.current) onDone();
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (openRef.current) fail(cause);
      else toast.error(say(t, failure(cause, 'taskActions.downloadLogFailed')));
    } finally {
      download.current = null;
      if (!controller.signal.aborted) setDownloading(false);
    }
  }

  return {
    busy: pending !== false,
    error,
    clear,
    pinned,
    togglePin: () => void run(togglePin, 'pin'),
    rename: (title: string) => void run(() => saveTitle(title), 'rename'),
    downloading,
    downloadLog: () => void downloadLog(),
  };
}

export type TaskActions = ReturnType<typeof useTaskActions>;
