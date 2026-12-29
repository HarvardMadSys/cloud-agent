'use client';

import '@/lib/i18n/dictionaries/sideChats';
import { useEffect, useState, type ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers';
import { useRead } from '@/components/providers/useRead';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { cancelAgentJob, deleteAgentSessions, type SideChatApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { cachedDateTimeFormat } from '@/lib/intlCache';
import { useAction } from '@/lib/useAction';
import { usePoll } from '@/lib/usePoll';
import { getErrorMessage, Refusal } from '@/lib/utils/errors';
import type { SideChatsMenuProps } from './LazySideChatsMenu';
import { REVIEW_OPENING } from './reviewPrompt';
import { sideChats, sideChatTurns } from './sideChatReads';
import { keepSideChat, markSideChatDeleted, sideChatKeys, sideChatTabOf } from './sideChatStorage';

const RUNNING_POLL_MS = 5_000;
/** A message sent in a side chat is not announced, so the list looks for itself. */
const IDLE_POLL_MS = 20_000;

export const isRunning = (chat: SideChatApi) => chat.state === 'running' || chat.state === 'queued';
const isReview = (chat: SideChatApi) => Boolean(chat.first_message?.startsWith(REVIEW_OPENING));

/** The prompt of a review's own first turn; its tab offers the fix only when it knows it. */
async function reviewPromptOf(userId: string, chat: SideChatApi): Promise<string | undefined> {
  const thread = await sideChatTurns.read(userId, chat.job_id);
  return thread?.jobs.find((job) => job.task_prompt.startsWith(REVIEW_OPENING))?.task_prompt;
}

/** A task's side chats and what can be done to one, for the workspace and a phone's sheet. */
export function useSideChats({
  threadId,
  userId,
  shown,
  chats,
  onOpen,
  onClose,
}: SideChatsMenuProps) {
  const t = useT();
  const { locale } = useLocale();
  const [deleting, setDeleting] = useState<SideChatApi | null>(null);
  const action = useAction<string>();
  // A read that failed keeps what is shown; the next one is not far.
  const { data, refresh: load, replace } = useRead(sideChats, [threadId], { active: shown });
  const listed = data ?? [];
  useEffect(() => {
    if (!shown) return undefined;
    return onAgentSessionsChanged(() => void load());
  }, [load, shown]);
  const running = listed.filter(isRunning).length;
  usePoll(
    load,
    !shown || listed.length === 0 ? null : running > 0 ? RUNNING_POLL_MS : IDLE_POLL_MS,
  );

  /** Its first message, or its kind and time: no two reviews read the same. */
  function nameOf(chat: SideChatApi) {
    const said = chat.first_message?.trim();
    if (said && !isReview(chat)) return said;
    const time = cachedDateTimeFormat(locale, 'sideChatTime', {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    }).format(new Date(chat.last_activity_at));
    return `${t(said ? 'review.tab' : 'sideChat.tab')} · ${time}`;
  }

  async function show(chat: SideChatApi) {
    const { job_id: jobId, sandbox_id: sandboxId, fork_anchor_job_id: anchorJobId } = chat;
    const known = sideChatTabOf(userId!, threadId, chat.thread_id);
    const tab = chats.find(({ id: open }) => open === known);
    if (tab) {
      onOpen(tab);
      return;
    }
    if (!sandboxId || !anchorJobId) throw new Refusal('sideChats.noWorkspace');
    const reviewPrompt = isReview(chat) ? await reviewPromptOf(userId!, chat) : undefined;
    const sideId = known ?? (`side-chat-${crypto.randomUUID()}` as const);
    // A tab that was closed in this browser still has its record, and its draft.
    if (!known) {
      keepSideChat(userId!, threadId, sideId, {
        anchorJobId,
        sandboxId,
        jobId,
        threadId: chat.thread_id,
        reviewSent: Boolean(reviewPrompt),
      });
    }
    onOpen({ id: sideId, anchor: { jobId: anchorJobId, sandboxId }, reviewPrompt });
  }

  async function remove(chat: SideChatApi) {
    // Read first: an open tab marks its record once it hears of the deletion.
    const known = sideChatTabOf(userId!, threadId, chat.thread_id);
    await deleteAgentSessions([chat.thread_id]);
    replace((old) => (old ?? []).filter((row) => row.thread_id !== chat.thread_id));
    if (!known) return;
    markSideChatDeleted(sideChatKeys(userId!, threadId, known).session);
    if (chats.some((tab) => tab.id === known)) onClose(known);
  }

  const asked: ReactNode = deleting ? (
    <ConfirmDialog
      title={t('sideChats.deleteTitle')}
      confirmLabel={t('sideChats.deleteYes')}
      cancelLabel={t('sideChats.deleteNo')}
      danger
      busy={action.busy !== false}
      error={action.cause ? getErrorMessage(action.cause) : undefined}
      onCancel={() => setDeleting(null)}
      onConfirm={() =>
        void action
          .run(() => remove(deleting), deleting.thread_id)
          .then((done) => {
            if (done) setDeleting(null);
          })
      }
    >
      {t('sideChats.deleteBody', { name: nameOf(deleting) })}
    </ConfirmDialog>
  ) : null;

  return {
    listed,
    running,
    load,
    action,
    nameOf,
    /** `done` runs once it is open; what kept it from opening is in `action`. */
    show: (chat: SideChatApi, done?: () => void) =>
      void action.run(async () => {
        await show(chat);
        done?.();
      }, chat.thread_id),
    stop: (chat: SideChatApi, done?: () => void) =>
      void action.run(async () => {
        await cancelAgentJob(chat.job_id);
        await load();
        done?.();
      }, chat.thread_id),
    askToDelete: (chat: SideChatApi) => {
      action.clear();
      setDeleting(chat);
    },
    /** The question before one is deleted, while it is asked. */
    asked,
  };
}

export type SideChats = ReturnType<typeof useSideChats>;
