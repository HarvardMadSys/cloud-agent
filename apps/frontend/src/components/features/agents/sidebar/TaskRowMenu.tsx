'use client';

import { useId, useRef, useState, type KeyboardEvent } from 'react';
import { useT } from '@/components/providers';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW_DESTRUCTIVE } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { ArchiveIcon } from './ArchiveControls';

/**
 * A row's More menu. Permanent deletion lives here rather than beside Pin and
 * Archive, so it is never one click from a hover or one tap on a phone, and
 * choosing it only opens the confirmation.
 *
 * The menu is drawn inside the row, so a key it handles stops there: the row
 * reorders on Alt + an arrow, and search results move focus on the arrows.
 */
export function TaskRowMenu({
  title,
  disabled,
  className,
  onDelete,
}: {
  title: string;
  disabled: boolean;
  className: string;
  onDelete: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 208, maxWidth: 260, preferredHeight: 64, maxHeight: 200 },
  });
  const contain = (handle: (event: KeyboardEvent<HTMLElement>) => void) =>
    function handled(event: KeyboardEvent<HTMLElement>) {
      handle(event);
      if (event.defaultPrevented) event.stopPropagation();
    };
  const label = t('sidebar.moreActions', { title });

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
        onClick={() => setOpen((current) => !current)}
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
            className={MENU_ROW_DESTRUCTIVE}
            onClick={() => {
              setOpen(false);
              // The confirmation gives focus back to what held it when it opened.
              trigger.current?.focus();
              onDelete();
            }}
          >
            <ArchiveIcon name="delete" />
            {t('sidebar.deleteForever')}
          </button>
        </div>
      ) : null}
    </>
  );
}
