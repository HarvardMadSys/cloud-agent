'use client';

import '@/lib/i18n/dictionaries/sideChats';
import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { IconButton } from '@/components/ui/IconButton';
import { TrashIcon } from '@/components/ui/icons';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW } from '@/components/ui/menuStyles';
import { StatusGlyph } from '@/components/ui/StatusGlyph';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import type { SideChatsMenuProps } from './LazySideChatsMenu';
import { isRunning, useSideChats } from './useSideChats';

/** The task's side chats: nothing until it has one, as no other list shows them. */
export function SideChatsMenu(props: SideChatsMenuProps) {
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { width: 288 },
  });
  const { listed, running, load, action, nameOf, show, stop, askToDelete, asked } =
    useSideChats(props);

  if (!props.userId || (listed.length === 0 && !asked)) return null;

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
        {running ? <StatusGlyph mark="running" /> : <SideChatIcon />}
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
                  onClick={() => show(chat, () => setOpen(false))}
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
                    // The button goes with the run, and would take the focus along.
                    onClick={() => stop(chat, () => menu.current?.focus())}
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
                    setOpen(false);
                    trigger.current?.focus();
                    askToDelete(chat);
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
      {asked}
    </>
  );
}

export function SideChatIcon() {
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

export function StopIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 14 14" fill="currentColor" className="h-3.5 w-3.5">
      <rect x="3" y="3" width="8" height="8" rx="1.5" />
    </svg>
  );
}
