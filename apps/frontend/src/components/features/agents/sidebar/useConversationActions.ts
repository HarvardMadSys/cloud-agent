import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers';
import { showActionToast, type ActionToastOptions } from '@/components/ui/ActionToast';
import {
  archiveAgentJob,
  deleteAgentSessions,
  pinAgentJob,
  restoreAgentJob,
  unpinAgentJob,
} from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { taskList } from '../taskList';
import { SESSION_ERROR_KEYS } from './ArchiveControls';
import type { useKnownConversations } from './knownConversations';
import type { SidebarConversation } from './useConversationList';

/**
 * The toasts of one account's archives and pins. They are drawn outside the
 * sidebar, so they are taken away with it or with the account, and a request
 * answered after that shows none.
 */
function accountToasts() {
  const ids = new Set<string>();
  let present = false;
  return {
    show(options: ActionToastOptions) {
      if (!present) return;
      ids.add(options.id);
      showActionToast(options);
    },
    attend() {
      present = true;
      return () => {
        present = false;
        for (const id of ids) toast.dismiss(id);
        ids.clear();
      };
    },
  };
}

/** Whether the control the reader just used was used from the keyboard. */
function usedKeyboard(): boolean {
  try {
    return document.activeElement?.matches(':focus-visible') ?? false;
  } catch {
    return false;
  }
}

/** Gives focus back to the control in use now or, once its row has gone, to the row beside that. */
function wayBack(): () => void {
  const used = document.activeElement as HTMLElement | null;
  const row = used?.closest('[aria-busy]');
  const links = [row?.nextElementSibling, row?.previousElementSibling].map((beside) =>
    beside?.querySelector('a'),
  );
  const places = used === document.body ? links : [used, ...links];
  return () => {
    const place =
      places.find((candidate) => candidate?.isConnected) ??
      document.querySelector<HTMLElement>('#agents-sidebar a[href="/"]');
    place?.focus();
  };
}

/** Gives a task's page the list's own way to archive or delete it. */
function usePageActions(
  archive: (key: string, jobId: string, subject: string) => void,
  requestDelete: (row: SidebarConversation) => void,
) {
  useEffect(() => {
    taskList.archive = (job) => void archive(job.threadId, job.id, job.title);
    taskList.remove = (job) =>
      requestDelete({
        key: job.threadId,
        job,
        jobIds: [job.id],
        archived: false,
        lastActivityAt: null,
      });
  });
  useEffect(
    () => () => {
      taskList.archive = undefined;
      taskList.remove = undefined;
    },
    [],
  );
}

/** Archive, pin and delete for the sidebar's rows, over the rows of the render that built them. */
export function useConversationActions({
  userId,
  pathname,
  activeKey,
  current,
  results,
  known: { knownRows, repin, hide },
  reload,
  reloadProjects,
  holdRows,
}: {
  userId: string | undefined;
  pathname: string;
  activeKey: string | null;
  current: SidebarConversation | undefined;
  /** The rows a search found. */
  results: SidebarConversation[];
  known: ReturnType<typeof useKnownConversations>;
  /** Reads the lists again, and gives that reload's number. */
  reload: () => number;
  reloadProjects: () => void;
  /** Turns the rows' actions off while they move under a still pointer (`useRowGuard`). */
  holdRows: () => void;
}) {
  const t = useT();
  const router = useRouter();
  const { toasts } = useMemo(() => ({ userId, toasts: accountToasts() }), [userId]);
  useEffect(() => toasts.attend(), [toasts]);
  // A row's key is there once for each archive or pin of it that is not answered yet.
  const [busyRows, setBusyRows] = useState<readonly string[]>([]);
  const [pendingDelete, setPendingDelete] = useState<SidebarConversation | null>(null);
  const deletion = useAction((cause) => {
    const code = cause instanceof APIError ? cause.code : undefined;
    // Own entries only: a code of `__proto__` must not find Object.prototype's.
    const reason =
      code && Object.hasOwn(SESSION_ERROR_KEYS, code)
        ? SESSION_ERROR_KEYS[code as keyof typeof SESSION_ERROR_KEYS]
        : undefined;
    return reason ? t(reason) : say(t, failure(cause, 'archive.deleteFailed'));
  });

  const page = useRef({ activeKey, pathname });
  page.current = { activeKey, pathname };
  /** Leaves the page of a task that has gone, unless the reader left it before the answer. */
  const leavePage = (key: string) => {
    const now = page.current;
    // The lists forget a row as its archive is announced: then the address tells.
    const stays = now.activeKey === null ? now.pathname === pathname : now.activeKey === key;
    if (activeKey === key && stays) router.replace('/');
  };

  /** Holds the row until the returned function is called. */
  function markBusy(key: string): () => void {
    setBusyRows((rows) => [...rows, key]);
    return () =>
      setBusyRows((rows) => {
        const at = rows.indexOf(key);
        return rows.filter((_, index) => index !== at);
      });
  }
  /** Says what was not done to a task, with Retry. */
  function sayFailed({
    message,
    retry,
    ...notice
  }: Pick<ActionToastOptions, 'id' | 'subject' | 'takeFocus' | 'returnFocus'> & {
    message: Message;
    retry: (keyboard: boolean) => Promise<void>;
  }) {
    toasts.show({
      ...notice,
      kind: 'error',
      message: say(t, message),
      action: { label: t('sidebar.retry'), run: (keyboard) => void retry(keyboard) },
    });
  }

  // Unarchiving is announced to every list (`agentSessionEvents.ts`), which
  // read again and show the row where it was.
  async function undoArchive(
    key: string,
    jobId: string,
    subject: string,
    returnFocus: () => void,
    keyboard: boolean,
  ) {
    try {
      await restoreAgentJob(jobId);
    } catch (cause) {
      sayFailed({
        id: `archived:${key}`,
        message: failure(cause, 'sessionArchive.restoreFailed'),
        subject,
        retry: (again) => undoArchive(key, jobId, subject, returnFocus, again),
        takeFocus: keyboard,
        returnFocus,
      });
    }
  }
  /** `subject`, the task's title, tells the notices of two archives in a row apart. */
  async function archive(key: string, jobId: string, subject: string) {
    const id = `archived:${key}`;
    const keyboard = usedKeyboard();
    const returnFocus = wayBack();
    const answered = markBusy(key);
    toast.dismiss(id);
    try {
      await archiveAgentJob(jobId);
      if (!keyboard) holdRows();
      hide(key);
      reload();
      reloadProjects();
      leavePage(key);
      toasts.show({
        id,
        message: t('sidebar.taskArchived'),
        subject,
        action: {
          label: t('sidebar.undoArchive'),
          run: (again) => void undoArchive(key, jobId, subject, returnFocus, again),
        },
        takeFocus: keyboard,
        returnFocus,
      });
    } catch (cause) {
      sayFailed({
        id,
        message: failure(cause, 'sidebar.archiveFailed'),
        subject,
        retry: () => archive(key, jobId, subject),
        returnFocus,
      });
    } finally {
      answered();
    }
  }
  function requestDelete(row: SidebarConversation) {
    deletion.clear();
    setPendingDelete(row);
  }
  function confirmDelete() {
    if (!pendingDelete) return;
    const { key } = pendingDelete;
    void deletion.run(async () => {
      await deleteAgentSessions([key]);
      hide(key);
      setPendingDelete(null);
      reload();
      reloadProjects();
      leavePage(key);
    });
  }

  async function setPinned(key: string, jobId: string, pinned: boolean, subject: string) {
    const id = `pinned:${key}`;
    const returnFocus = wayBack();
    const answered = markBusy(key);
    toast.dismiss(id);
    // Read before the request: its answer is announced to the sidebar, which
    // forgets the row it knew until the lists are read again. Without the row
    // each list would move it when its own read came back, the project first
    // and the pinned rows later, in place of both at once.
    const previous =
      knownRows.get(key) ??
      results.find((row) => row.key === key) ??
      (current?.key === key ? current : undefined);
    try {
      const result = await (pinned ? pinAgentJob(jobId) : unpinAgentJob(jobId));
      const refresh = reload();
      if (previous) {
        const pinnedAt = pinned ? (result?.pinned_at ?? new Date().toISOString()) : undefined;
        repin({ ...previous, job: { ...previous.job, pinnedAt } }, refresh);
      }
      reloadProjects();
    } catch (cause) {
      sayFailed({
        id,
        message: failure(cause, pinned ? 'sidebar.pinFailed' : 'sidebar.unpinFailed'),
        subject,
        retry: () => setPinned(key, jobId, pinned, subject),
        returnFocus,
      });
    } finally {
      answered();
    }
  }
  usePageActions(archive, requestDelete);
  return {
    busyRows,
    archive,
    setPinned,
    requestDelete,
    /** The deletion being confirmed or sent, with its row. */
    deletion: {
      row: pendingDelete,
      busy: deletion.busy,
      error: deletion.error,
      cancel: () => setPendingDelete(null),
      confirm: confirmDelete,
    },
  };
}
