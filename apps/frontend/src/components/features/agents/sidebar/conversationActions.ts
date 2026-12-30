import {
  useEffect,
  useMemo,
  useState,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
} from 'react';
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
import { failure, say, type Message, type Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { taskList } from '../taskList';
import { SESSION_ERROR_KEYS } from './ArchiveControls';
import type { SidebarPinUpdate } from './SidebarRows';
import type { SidebarConversation } from './useConversationList';
import type { SelectedConversation } from './useSelectedConversation';

/**
 * The toasts of one account's archives. They are drawn outside the sidebar, so
 * they are taken away with it or with the account, and a request answered
 * after that shows none.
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

/** Why an archive or a pin failed, and the title of its task. */
interface ActionError {
  message: Message;
  subject: string;
}

export function useConversationActionState(userId: string | undefined) {
  const t = useT();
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
  const [actionError, setActionError] = useState<ActionError | null>(null);
  return {
    busyRows,
    /** Holds the row until the returned function is called. */
    markBusy(key: string): () => void {
      setBusyRows((rows) => [...rows, key]);
      return () =>
        setBusyRows((rows) => {
          const at = rows.indexOf(key);
          return rows.filter((_, index) => index !== at);
        });
    },
    pendingDelete,
    setPendingDelete,
    deletion,
    actionError,
    setActionError,
    showToast: toasts.show,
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

/** Gives focus to the row beside the focused one, once that one has gone. */
function focusRowBeside(): () => void {
  const row = document.activeElement?.closest('[aria-busy]');
  const links = [row?.nextElementSibling, row?.previousElementSibling].map((beside) =>
    beside?.querySelector('a'),
  );
  return () => {
    const link =
      links.find((candidate) => candidate?.isConnected) ??
      document.querySelector<HTMLElement>('#agents-sidebar a[href="/"]');
    link?.focus();
  };
}

/** Gives a task's page the list's own way to archive or delete it. */
export function usePageActions({
  archiveConversation,
  requestDelete,
}: Pick<ReturnType<typeof conversationActions>, 'archiveConversation' | 'requestDelete'>) {
  useEffect(() => {
    taskList.archive = (job) => void archiveConversation(job.threadId, job.id, job.title);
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
export function conversationActions(
  {
    markBusy,
    setPendingDelete,
    deletion,
    setActionError,
    showToast,
  }: ReturnType<typeof useConversationActionState>,
  {
    activeKey,
    current,
    search,
    knownRows,
    pinUpdates,
    refreshRef,
    router,
    t,
    reload,
    reloadProjects,
    setSelected,
    setHiddenThreads,
    holdRows,
    listShown,
  }: {
    /** Whether the reader sees the list, where a failure is said. */
    listShown: boolean;
    activeKey: string | null;
    current: SidebarConversation | undefined;
    search: { rows: SidebarConversation[] };
    knownRows: Map<string, SidebarConversation>;
    pinUpdates: Map<string, SidebarPinUpdate>;
    refreshRef: MutableRefObject<number>;
    router: { replace: (href: string) => void };
    t: Translator;
    reload: () => void;
    reloadProjects: () => void;
    setSelected: Dispatch<SetStateAction<SelectedConversation | null>>;
    setHiddenThreads: Dispatch<SetStateAction<Set<string>>>;
    /** Turns the rows' actions off while they move under a still pointer (`useRowGuard`). */
    holdRows: () => void;
  },
) {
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
      showToast({
        id: `archived:${key}`,
        kind: 'error',
        message: say(t, failure(cause, 'sessionArchive.restoreFailed')),
        subject,
        action: {
          label: t('sidebar.retry'),
          run: (again) => void undoArchive(key, jobId, subject, returnFocus, again),
        },
        takeFocus: keyboard,
        returnFocus,
      });
    }
  }
  /** `subject`, the task's title, tells the notices of two archives in a row apart. */
  async function archiveConversation(key: string, jobId: string, subject: string) {
    const keyboard = usedKeyboard();
    const returnFocus = focusRowBeside();
    const answered = markBusy(key);
    setActionError(null);
    try {
      await archiveAgentJob(jobId);
      if (!keyboard) holdRows();
      setHiddenThreads((old) => new Set(old).add(key));
      reload();
      reloadProjects();
      if (activeKey === key) router.replace('/');
      showToast({
        id: `archived:${key}`,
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
      const message = failure(cause, 'sidebar.archiveFailed');
      if (listShown) setActionError({ message, subject });
      else
        showToast({
          id: `archived:${key}`,
          kind: 'error',
          message: say(t, message),
          subject,
          action: {
            label: t('sidebar.retry'),
            run: () => void archiveConversation(key, jobId, subject),
          },
        });
    } finally {
      answered();
    }
  }
  function requestDelete(row: SidebarConversation) {
    deletion.clear();
    setPendingDelete(row);
  }
  const confirmDelete = ({ key }: SidebarConversation) =>
    deletion.run(async () => {
      await deleteAgentSessions([key]);
      setHiddenThreads((old) => new Set(old).add(key));
      setPendingDelete(null);
      reload();
      reloadProjects();
      if (activeKey === key) router.replace('/');
    });
  async function setConversationPinned(
    key: string,
    jobId: string,
    pinned: boolean,
    subject: string,
  ) {
    const answered = markBusy(key);
    setActionError(null);
    // Read before the request: its answer is announced to the sidebar, which
    // forgets the row it knew until the lists are read again. Without the row
    // each list would move it when its own read came back, the project first
    // and the pinned rows later, in place of both at once.
    const previous =
      knownRows.get(key) ??
      search.rows.find((row) => row.key === key) ??
      (current?.key === key ? current : undefined);
    try {
      const result = await (pinned ? pinAgentJob(jobId) : unpinAgentJob(jobId));
      if (previous) {
        const row = {
          ...previous,
          job: {
            ...previous.job,
            pinnedAt: pinned ? (result?.pinned_at ?? new Date().toISOString()) : undefined,
          },
        };
        const revision = refreshRef.current + 1;
        pinUpdates.set(key, { row, refresh: revision });
        knownRows.set(key, row);
        setSelected((old) => (old?.row.key === key ? { ...old, row, refresh: revision } : old));
      }
      reload();
      reloadProjects();
    } catch (cause) {
      const message = failure(cause, pinned ? 'sidebar.pinFailed' : 'sidebar.unpinFailed');
      setActionError({ message, subject });
    } finally {
      answered();
    }
  }
  return { archiveConversation, requestDelete, confirmDelete, setConversationPinned };
}
