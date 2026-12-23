'use client';

import { Fragment, useId, useRef, useState, type ReactNode } from 'react';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
  menuRowClass,
} from './menuStyles';
import { usePopupMenu } from './usePopupMenu';
import { MoreIcon, MoreVerticalIcon } from '@/components/ui/icons';

export interface RowMenuItem {
  label: string;
  /** Its accessible name, where the label alone does not say what it acts on. */
  name?: string;
  /** Told the menu's button, which has the focus again. */
  onSelect: (trigger: HTMLButtonElement) => void;
  title?: string;
  icon?: ReactNode;
  destructive?: boolean;
  disabled?: boolean;
  /** Set off by a rule above it. */
  separated?: boolean;
}

/** A row's less frequent actions behind one "more" button. Choosing one refocuses the button. */
export function RowMenu({
  label,
  items,
  width = 176,
  disabled = false,
  busy,
  vertical = false,
  focusName,
  endsRow = true,
}: {
  label: string;
  items: RowMenuItem[];
  width?: number;
  disabled?: boolean;
  /** Ignores presses but, unlike `disabled`, keeps focus. */
  busy?: boolean;
  /** Draw the button's three dots in a column. */
  vertical?: boolean;
  /** The button's `data-focus`, for a page that returns focus to it by name. */
  focusName?: string;
  /** The button is the last thing in its row, so its dots end where the column does. */
  endsRow?: boolean;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { width },
  });
  if (items.length === 0) return null;
  return (
    <>
      <button
        ref={trigger}
        type="button"
        data-focus={focusName}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        disabled={disabled}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) setOpen(!open);
        }}
        onKeyDown={(event) => {
          if (!busy) popup.triggerKeyDown(event);
        }}
        className={`ui-icon-button ui-button-ghost ${endsRow ? 'ui-ghost-end' : ''} aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11`}
      >
        {vertical ? <MoreVerticalIcon /> : <MoreIcon />}
      </button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={label}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={popup.onKeyDown}
        >
          {items.map((item) => (
            <Fragment key={item.label}>
              {item.separated ? <div role="separator" className={MENU_DIVIDER} /> : null}
              <button
                type="button"
                role="menuitem"
                tabIndex={-1}
                aria-label={item.name}
                title={item.title}
                disabled={item.disabled}
                className={
                  item.disabled
                    ? menuRowClass({ disabled: true })
                    : item.destructive
                      ? MENU_ROW_DESTRUCTIVE
                      : MENU_ROW
                }
                onClick={() => {
                  if (!trigger.current) return;
                  setOpen(false);
                  trigger.current.focus();
                  item.onSelect(trigger.current);
                }}
              >
                {item.icon}
                {item.label}
              </button>
            </Fragment>
          ))}
        </div>
      ) : null}
    </>
  );
}
