'use client';

import Link from 'next/link';
import { Fragment, useId, useRef, useState, type ReactNode, type RefObject } from 'react';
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
import { IconButton } from './IconButton';

export interface RowMenuItem {
  label: string;
  /** Its accessible name, where the label alone does not say what it acts on. */
  name?: string;
  /** The page that it opens, in place of `onSelect`. */
  href?: string;
  /** Told the menu's button, which has the focus again. */
  onSelect?: (trigger: HTMLButtonElement) => void;
  title?: string;
  icon?: ReactNode;
  destructive?: boolean;
  disabled?: boolean;
  /** Set off by a rule above it. */
  separated?: boolean;
}

/** The rows of a menu of actions. Choosing one closes the menu and refocuses its button. */
export function MenuItems({
  items,
  trigger,
  onChosen,
}: {
  items: RowMenuItem[];
  trigger: RefObject<HTMLButtonElement>;
  onChosen: () => void;
}) {
  const choose = ({ onSelect }: RowMenuItem) => {
    if (!trigger.current) return;
    onChosen();
    trigger.current.focus();
    onSelect?.(trigger.current);
  };
  return (
    <>
      {items.map((item) => {
        const row = {
          role: 'menuitem',
          tabIndex: -1,
          'aria-label': item.name,
          title: item.title,
          onClick: () => choose(item),
        };
        const look = item.destructive ? MENU_ROW_DESTRUCTIVE : MENU_ROW;
        return (
          <Fragment key={item.label}>
            {item.separated ? <div role="separator" className={MENU_DIVIDER} /> : null}
            {item.href !== undefined && !item.disabled ? (
              <Link {...row} href={item.href} className={look}>
                {item.icon}
                {item.label}
              </Link>
            ) : (
              <button
                {...row}
                type="button"
                disabled={item.disabled}
                className={item.disabled ? menuRowClass({ disabled: true }) : look}
              >
                {item.icon}
                {item.label}
              </button>
            )}
          </Fragment>
        );
      })}
    </>
  );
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
      <IconButton
        ref={trigger}
        data-focus={focusName}
        label={label}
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
        className={endsRow ? 'ui-ghost-end' : ''}
      >
        {vertical ? <MoreVerticalIcon /> : <MoreIcon />}
      </IconButton>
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
          <MenuItems items={items} trigger={trigger} onChosen={() => setOpen(false)} />
        </div>
      ) : null}
    </>
  );
}
