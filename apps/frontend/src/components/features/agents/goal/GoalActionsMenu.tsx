'use client';

import { useId, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
  menuRowClass,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { MoreIcon, PencilIcon, TrashIcon } from '@/components/ui/icons';

export function GoalActionsMenu({
  triggerRef,
  canEdit,
  disabled,
  onEdit,
  onClear,
}: {
  triggerRef: RefObject<HTMLButtonElement>;
  canEdit: boolean;
  disabled: boolean;
  onEdit: () => void;
  onClear: () => void;
}) {
  const t = useT();
  const id = useId();
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef,
    menuRef: menu,
    placement: { gap: 4, preferredHeight: 140, maxHeight: 320 },
  });

  function choose(action: () => void) {
    setOpen(false);
    triggerRef.current?.focus();
    action();
  }

  return (
    <div className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-label={t('goal.options')}
        title={t('goal.options')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-focus-ring inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-hover hover:text-foreground disabled:opacity-40 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
      >
        <MoreIcon />
      </button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={t('goal.options')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-44`}
          onKeyDown={popup.onKeyDown}
        >
          {canEdit ? (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              disabled={disabled}
              title={t('goal.editHint')}
              onClick={() => choose(onEdit)}
              className={disabled ? menuRowClass({ disabled: true }) : MENU_ROW}
            >
              <PencilIcon />
              {t('goal.edit')}
            </button>
          ) : null}
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            disabled={disabled}
            title={t('goal.clearHint')}
            onClick={() => choose(onClear)}
            className={disabled ? menuRowClass({ disabled: true }) : MENU_ROW_DESTRUCTIVE}
          >
            <TrashIcon />
            {t('goal.clear')}
          </button>
        </div>
      ) : null}
    </div>
  );
}
