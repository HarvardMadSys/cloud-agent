'use client';

import '@/lib/i18n/dictionaries/sideChats';
import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { IconButton } from '@/components/ui/IconButton';
import { CloseIcon, PlusIcon, TrashIcon } from '@/components/ui/icons';
import { SheetGroup, SheetRow } from '@/components/ui/SheetList';
import { StatusGlyph } from '@/components/ui/StatusGlyph';
import { sideChatName } from '../workspace/partNames';
import type { SideChatTab } from '../workspace/useWorkspaceTabs';
import { SideChatIcon, StopIcon } from './SideChatsMenu';
import { isRunning, type SideChats } from './useSideChats';

/** A chat, and what can be done to it, at the end of its row. */
function ChatRow({
  name,
  running = false,
  onOpen,
  children,
}: {
  name: string;
  running?: boolean;
  onOpen: () => void;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <div className="flex items-center border-border pr-1.5 [&:not(:first-child)]:border-t">
      <SheetRow
        icon={running ? <StatusGlyph mark="running" /> : <SideChatIcon />}
        label={name}
        aria-label={running ? t('sideChats.running', { name }) : undefined}
        onClick={onOpen}
      />
      {children}
    </div>
  );
}

/**
 * The page of a phone's sheet with the task's side chats: those the service has, and those opened
 * here that nothing was sent in yet, which only their tab holds.
 */
export function SideChatRows({
  sideChats: { listed, nameOf, show, stop, askToDelete, action },
  unsent,
  onNew,
  onOpen,
  onClose,
}: {
  sideChats: SideChats;
  unsent: SideChatTab[];
  onNew: () => void;
  onOpen: (chat: SideChatTab) => void;
  onClose: (id: SideChatTab['id']) => void;
}) {
  const t = useT();
  return (
    <>
      <SheetGroup>
        <SheetRow icon={<PlusIcon />} label={t('sideChat.new')} onClick={onNew} />
      </SheetGroup>
      {listed.length + unsent.length > 0 ? (
        <SheetGroup label={t('sideChats.title')}>
          {unsent.map((chat) => {
            const name = sideChatName(chat, t);
            return (
              <ChatRow key={chat.id} name={name} onOpen={() => onOpen(chat)}>
                <IconButton label={t('sideChat.close', { name })} onClick={() => onClose(chat.id)}>
                  <CloseIcon size={14} />
                </IconButton>
              </ChatRow>
            );
          })}
          {listed.map((chat) => {
            const name = nameOf(chat);
            const running = isRunning(chat);
            return (
              <ChatRow key={chat.thread_id} name={name} running={running} onOpen={() => show(chat)}>
                {running ? (
                  <IconButton
                    label={t('sideChats.stop', { name })}
                    aria-disabled={action.busy === chat.thread_id}
                    onClick={() => stop(chat)}
                  >
                    <StopIcon />
                  </IconButton>
                ) : null}
                <IconButton
                  danger
                  label={t('sideChats.delete', { name })}
                  onClick={() => askToDelete(chat)}
                >
                  <TrashIcon size={16} />
                </IconButton>
              </ChatRow>
            );
          })}
        </SheetGroup>
      ) : null}
      {action.error ? (
        <ErrorText role="alert" className="mt-2 px-1 text-[13px]">
          {action.error}
        </ErrorText>
      ) : null}
    </>
  );
}
