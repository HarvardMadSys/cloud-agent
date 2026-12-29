'use client';

import '@/lib/i18n/dictionaries/sideChats';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useLocale, useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ErrorText } from '@/components/ui/ErrorText';
import { IconButton } from '@/components/ui/IconButton';
import { TrashIcon } from '@/components/ui/icons';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW } from '@/components/ui/menuStyles';
import { StatusGlyph } from '@/components/ui/StatusGlyph';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import {
  cancelAgentJob,
  deleteAgentSessions,
  getAgentJobThread,
  listSideChats,
  type SideChatApi,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { cachedDateTimeFormat } from '@/lib/intlCache';
import { useAction } from '@/lib/useAction';
import { usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';
import { REVIEW_OPENING } from '../conversation/reviewPrompt';
import {
  keepSideChat,
  markSideChatDeleted,
  sideChatKeys,
  sideChatTabOf,
} from '../conversation/sideChatStorage';
import type { SideChatsMenuProps } from './LazySideChatsMenu';

const RUNNING_POLL_MS = 5_000;
/** A message sent in a side chat is not announced, so the list looks for itself. */
const IDLE_POLL_MS = 20_000;

const isRunning = (chat: SideChatApi) => chat.state === 'running' || chat.state === 'queued';
const isReview = (chat: SideChatApi) => Boolean(chat.first_message?.startsWith(REVIEW_OPENING));

/** The prompt of a review's own first turn; its tab offers the fix only when it knows it. */
async function reviewPromptOf(chat: SideChatApi): Promise<string | undefined> {
  const thread = await getAgentJobThread(chat.job_id);
  return thread?.jobs.find((job) => job.task_prompt.startsWith(REVIEW_OPENING))?.task_prompt;
}

/** The task's side chats: nothing until it has one, as no other list shows them. */
export function SideChatsMenu({
  threadId,
  userId,
  shown,
  chats,
  onOpen,
  onClose,
}: SideChatsMenuProps) {
  const t = useT();
  const { locale } = useLocale();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [listed, setListed] = useState<SideChatApi[]>([]);
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState<SideChatApi | null>(null);
  const action = useAction<string>();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { width: 288 },
  });

  const newest = useRef(0);
  const load = useCallback(async () => {
    const read = ++newest.current;
    const answer = await listSideChats(threadId).catch(() => null);
    // A read that failed keeps what is shown; the next one is not far.
    if (answer && read === newest.current) setListed(answer);
  }, [threadId]);
  useEffect(() => {
    if (!shown) return undefined;
    void load();
    return onAgentSessionsChanged(() => void load());
  }, [load, shown]);
  const running = listed.filter(isRunning).length;
  usePoll(
    load,
    !shown || listed.length === 0 ? null : running > 0 ? RUNNING_POLL_MS : IDLE_POLL_MS,
  );

  if (!userId || (listed.length === 0 && !deleting)) return null;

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
    if (!sandboxId || !anchorJobId) return;
    const known = sideChatTabOf(userId!, threadId, chat.thread_id);
    const tab = chats.find(({ id: open }) => open === known);
    if (tab) {
      onOpen(tab);
      return;
    }
    const reviewPrompt = isReview(chat) ? await reviewPromptOf(chat) : undefined;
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
    setListed((shown) => shown.filter((row) => row.thread_id !== chat.thread_id));
    if (!known) return;
    markSideChatDeleted(sideChatKeys(userId!, threadId, known).session);
    if (chats.some((tab) => tab.id === known)) onClose(known);
  }

  const label = running ? t('sideChats.titleRunning', { count: running }) : t('sideChats.title');
  return (
    <>
      <IconButton
        ref={trigger}
        label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          if (!open) {
            action.clear();
            void load();
          }
          setOpen(!open);
        }}
        onKeyDown={popup.triggerKeyDown}
        className="h-9 w-9"
      >
        {running ? <StatusGlyph mark="running" /> : <ListIcon />}
      </IconButton>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={t('sideChats.title')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={popup.onKeyDown}
        >
          {listed.map((chat) => {
            const name = nameOf(chat);
            return (
              <div key={chat.thread_id} role="none" className="flex shrink-0 items-center">
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  title={name}
                  aria-label={isRunning(chat) ? t('sideChats.running', { name }) : undefined}
                  onClick={() =>
                    void action.run(async () => {
                      await show(chat);
                      setOpen(false);
                    }, chat.thread_id)
                  }
                  className={`${MENU_ROW} min-w-0 flex-1`}
                >
                  {isRunning(chat) ? <StatusGlyph mark="running" /> : null}
                  <span className="truncate">{name}</span>
                </button>
                {isRunning(chat) ? (
                  <IconButton
                    role="menuitem"
                    tabIndex={-1}
                    label={t('sideChats.stop', { name })}
                    title={t('sideChats.stop', { name })}
                    aria-disabled={action.busy === chat.thread_id}
                    onClick={() =>
                      void action.run(async () => {
                        await cancelAgentJob(chat.job_id);
                        await load();
                        // The button goes with the run, and would take the focus along.
                        menu.current?.focus();
                      }, chat.thread_id)
                    }
                  >
                    <StopIcon />
                  </IconButton>
                ) : null}
                <IconButton
                  role="menuitem"
                  tabIndex={-1}
                  danger
                  label={t('sideChats.delete', { name })}
                  title={t('sideChats.delete', { name })}
                  onClick={() => {
                    action.clear();
                    setOpen(false);
                    trigger.current?.focus();
                    setDeleting(chat);
                  }}
                >
                  <TrashIcon size={14} />
                </IconButton>
              </div>
            );
          })}
          {action.error ? (
            <ErrorText role="alert" className="px-2.5 py-1.5 text-[13px]">
              {action.error}
            </ErrorText>
          ) : null}
        </div>
      ) : null}
      {deleting ? (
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
      ) : null}
    </>
  );
}

function ListIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-4 w-4 shrink-0"
    >
      <path d="M4 5.5h16v11h-9l-4 3.5v-3.5H4v-11Z" />
      <path d="M8 9.5h8M8 12.5h5" />
    </svg>
  );
}

function StopIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 14 14" fill="currentColor" className="h-3.5 w-3.5">
      <rect x="3" y="3" width="8" height="8" rx="1.5" />
    </svg>
  );
}
