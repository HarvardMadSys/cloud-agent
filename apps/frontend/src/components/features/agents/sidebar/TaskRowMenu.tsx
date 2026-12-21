'use client';

import { useId, useRef, type KeyboardEvent } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { ArchiveIcon } from './ArchiveControls';

/** The pin on a row's Pin menu item; filled while pinned. */
export function PinIcon({ filled }: { filled: boolean }) {
  return (
    <svg
      className="h-3.5 w-3.5"
      viewBox="0 0 24 24"
      fill={filled ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth={1.8}
      aria-hidden="true"
    >
      <path
        d="m15 4 5 5-3.5 1.5-4 4L13 19l-1 1-3.5-4.5-4.5-3.5 1-1 4.5.5 4-4L15 4ZM5 19l4-4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/**
 * A row's More menu, which holds all of its actions: Pin (or Unpin), Archive
 * and permanent deletion. They are not buttons of the row, so they take no
 * room from the title. Deletion is never one click from a hover or one tap on
 * a phone, and choosing it only opens the confirmation. A long press on the
 * row opens the menu on a touch screen; the row owns `open` for that.
 *
 * The menu is drawn inside the row, so a key it handles stops there: the row
 * reorders on Alt + an arrow, and search results move focus on the arrows.
 */
export function TaskRowMenu({
  title,
  disabled,
  className,
  open,
  onOpenChange: setOpen,
  pinned,
  pinDisabled,
  onPin,
  archiveDisabled,
  onArchive,
  onDelete,
}: {
  title: string;
  disabled: boolean;
  className: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pinned: boolean;
  pinDisabled: boolean;
  onPin: () => void;
  archiveDisabled: boolean;
  onArchive: () => void;
  onDelete: () => void;
}) {
  const t = useT();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    // Three rows, touch-sized on a touch screen.
    placement: { gap: 4, width: 208, maxWidth: 260, preferredHeight: 152, maxHeight: 200 },
  });
  const contain = (handle: (event: KeyboardEvent<HTMLElement>) => void) =>
    function handled(event: KeyboardEvent<HTMLElement>) {
      handle(event);
      if (event.defaultPrevented) event.stopPropagation();
    };
  const label = t('sidebar.moreActions', { title });
  // Focus goes back to More first: the delete confirmation gives focus back
  // to what held it when it opened.
  const choose = (action: () => void) => () => {
    setOpen(false);
    trigger.current?.focus();
    action();
  };

  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        title={t('sidebar.moreActionsTask')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        onClick={() => setOpen(!open)}
        onKeyDown={contain(popup.triggerKeyDown)}
        className={className}
      >
        <ArchiveIcon name="more" />
      </button>
      {open ? (
        // `data-row-action` keeps a press on the panel from dragging the row,
        // and the empty title keeps the row's reorder hint off the menu.
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label={label}
          title=""
          data-row-action
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={contain(popup.onKeyDown)}
        >
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            disabled={pinDisabled}
            className={MENU_ROW}
            onClick={choose(onPin)}
          >
            <PinIcon filled={pinned} />
            {t(pinned ? 'sidebar.unpinTask' : 'sidebar.pinTask')}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            disabled={archiveDisabled}
            className={MENU_ROW}
            onClick={choose(onArchive)}
          >
            <ArchiveIcon name="archive" />
            {t('sidebar.archiveTask')}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW_DESTRUCTIVE}
            onClick={choose(onDelete)}
          >
            <ArchiveIcon name="delete" />
            {t('sidebar.deleteForever')}
          </button>
        </div>
      ) : null}
    </>
  );
}
