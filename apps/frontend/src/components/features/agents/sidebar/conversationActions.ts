import { useState, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import { archiveAgentJob, deleteAgentSessions, pinAgentJob, unpinAgentJob } from '@/lib/api/agents';
import { failure, say, type Message, type Translator } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { SESSION_ERROR_KEYS } from './ArchiveControls';
import type { SidebarPinUpdate } from './SidebarRows';
import type { SidebarConversation } from './useConversationList';
import type { SelectedConversation } from './useSelectedConversation';

/**
 * What the row actions are doing: the row being archived or pinned, the row
 * whose deletion is being confirmed and whether it is being sent, and the
 * last errors.
 */
export function useConversationActionState() {
  const [archiving, setArchiving] = useState<string | null>(null);
  const [pinning, setPinning] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<SidebarConversation | null>(null);
  const [deletingBusy, setDeletingBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<Message | null>(null);
  return {
    archiving,
    setArchiving,
    pinning,
    setPinning,
    pendingDelete,
    setPendingDelete,
    deletingBusy,
    setDeletingBusy,
    deleteError,
    setDeleteError,
    actionError,
    setActionError,
  };
}

/**
 * Archive, pin and delete for the sidebar's rows. The sidebar builds them on
 * every render, so each reads the rows of the render that built it.
 */
export function conversationActions(
  {
    pendingDelete,
    setArchiving,
    setPinning,
    setPendingDelete,
    setDeletingBusy,
    setDeleteError,
    setActionError,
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
  }: {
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
  },
) {
  async function archiveConversation(key: string, jobId: string) {
    setArchiving(key);
    setActionError(null);
    try {
      await archiveAgentJob(jobId);
      setHiddenThreads((old) => new Set(old).add(key));
      reload();
      reloadProjects();
      if (activeKey === key) router.replace('/');
    } catch (cause) {
      setActionError(failure(cause, 'sidebar.archiveFailed'));
    } finally {
      setArchiving(null);
    }
  }
  function requestDelete(row: SidebarConversation) {
    setDeleteError(null);
    setPendingDelete(row);
  }
  async function confirmDelete() {
    if (!pendingDelete) return;
    const { key } = pendingDelete;
    setDeletingBusy(true);
    setDeleteError(null);
    try {
      await deleteAgentSessions([key]);
      setHiddenThreads((old) => new Set(old).add(key));
      setPendingDelete(null);
      reload();
      reloadProjects();
      if (activeKey === key) router.replace('/');
    } catch (cause) {
      const code = cause instanceof APIError ? cause.code : undefined;
      // Own entries only: a code of `__proto__` must not find Object.prototype's.
      const reason =
        code && Object.hasOwn(SESSION_ERROR_KEYS, code)
          ? SESSION_ERROR_KEYS[code as keyof typeof SESSION_ERROR_KEYS]
          : undefined;
      setDeleteError(reason ? t(reason) : say(t, failure(cause, 'archive.deleteFailed')));
    } finally {
      setDeletingBusy(false);
    }
  }
  async function setConversationPinned(key: string, jobId: string, _repo: string, pinned: boolean) {
    setPinning(key);
    setActionError(null);
    // Read before the request: its answer is announced to the sidebar, which
    // forgets the row it knew until the lists are read again. Without the row
    // each list would move it when its own read came back, the project first
    // and the pinned rows later, in place of both at once.
    const previous = knownRows.get(key) ?? search.rows.find((row) => row.key === key) ?? current;
    try {
      const result = await (pinned ? pinAgentJob(jobId) : unpinAgentJob(jobId));
      if (previous?.key === key) {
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
      setActionError(failure(cause, 'sidebar.pinFailed'));
    } finally {
      setPinning(null);
    }
  }
  return { archiveConversation, requestDelete, confirmDelete, setConversationPinned };
}
