'use client';

import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { ForkKind } from '../fork/forkKinds';
import { ForkMenuItem } from '../fork/ForkMenuItem';
import type { AgentJob } from '../types';
import { ErrorText } from '@/components/ui/ErrorText';
import { DownloadIcon, MoreIcon } from '@/components/ui/icons';
import { IconButton } from '@/components/ui/IconButton';
import { RenameTaskDialog } from './RenameTaskDialog';
import { useTaskActions } from './useTaskActions';

export function ThreadActions({
  job,
  forkBlocked,
  making,
  onFork,
  onRename,
  onEnvironment,
}: {
  job: AgentJob;
  forkBlocked: TranslationKey | null;
  making: ForkKind | null;
  onFork: (kind: 'fork' | 'join') => void;
  onRename: (title: string) => void;
  onEnvironment?: () => void;
}) {
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);

  function close() {
    setOpen(false);
    setRenaming(false);
    clear();
    trigger.current?.focus();
  }

  const actions = useTaskActions({ job, open, onRename, onDone: close });
  const { busy, error, clear, pinned, downloading } = actions;

  const popup = usePopupMenu({
    open,
    onOpenChange: (nextOpen) => {
      if (nextOpen) clear();
      setOpen(nextOpen);
    },
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 216, maxWidth: 240, preferredHeight: 220, maxHeight: 400 },
  });

  const itemClass = (inactive: boolean) => (inactive ? menuRowClass({ disabled: true }) : MENU_ROW);
  return (
    <div className="relative shrink-0">
      <IconButton
        ref={trigger}
        label={t('taskActions.options')}
        tip={t('taskActions.options')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          clear();
          setOpen(!open);
        }}
        onKeyDown={popup.triggerKeyDown}
      >
        <MoreIcon size={20} />
      </IconButton>
      {open && (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={t('taskActions.options')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-48`}
          onKeyDown={popup.onKeyDown}
        >
          <button
            role="menuitem"
            tabIndex={-1}
            disabled={busy}
            className={itemClass(busy)}
            onClick={() => {
              clear();
              setOpen(false);
              setRenaming(true);
            }}
          >
            {t('taskActions.rename')}
          </button>
          {onEnvironment && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={itemClass(false)}
              onClick={() => {
                setOpen(false);
                onEnvironment();
              }}
            >
              {t('environment.configure')}
            </button>
          )}
          <button
            role="menuitem"
            tabIndex={-1}
            aria-disabled={busy}
            className={itemClass(busy)}
            onClick={actions.togglePin}
          >
            {t(pinned ? 'taskActions.unpin' : 'taskActions.pin')}
          </button>
          {(['fork', 'join'] as const).map((kind) => (
            <ForkMenuItem
              key={kind}
              kind={kind}
              blocked={forkBlocked}
              making={making}
              busy={busy}
              onSelect={() => {
                close();
                onFork(kind);
              }}
            />
          ))}
          <button
            role="menuitem"
            tabIndex={-1}
            aria-disabled={downloading}
            aria-busy={downloading}
            className={itemClass(downloading)}
            onClick={actions.downloadLog}
          >
            {t(downloading ? 'taskActions.downloadingLog' : 'taskActions.downloadLog')}
            <DownloadIcon size={14} className="ml-auto text-muted" />
          </button>
          {error && (
            <ErrorText role="alert" className="px-3 py-2 text-xs">
              {error}
            </ErrorText>
          )}
        </div>
      )}
      {renaming && (
        <RenameTaskDialog
          name={job.title}
          actions={actions}
          returnFocus={trigger}
          onClose={close}
        />
      )}
    </div>
  );
}
