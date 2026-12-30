'use client';

import { useId, useLayoutEffect, useRef, useState } from 'react';
import { Button } from './Button';
import { MENU_ACTIONS, MENU_LABEL, MENU_POSITIONED } from './menuStyles';
import { PopupChevron } from './PopupChevron';
import { MenuItems, type RowMenuItem } from './RowMenu';
import { usePopupMenu } from './usePopupMenu';

/** A button with words, such as Export, that opens a menu of the ways to do it. */
export function MenuButton({
  label,
  items,
  note,
  width = 208,
  busy = false,
  held,
}: {
  label: string;
  items: RowMenuItem[];
  /** A line over the actions that holds for each of them, such as a limit. */
  note?: string;
  width?: number;
  /** Ignores presses, but keeps the focus. An open menu closes. */
  busy?: boolean;
  /** The same, while something else has to end first. */
  held?: boolean;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const waiting = busy || held;
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { width },
  });
  useLayoutEffect(() => {
    if (!waiting || !open) return;
    if (menu.current?.contains(document.activeElement)) trigger.current?.focus();
    setOpen(false);
  }, [waiting, open]);
  return (
    <>
      <Button
        ref={trigger}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        busy={busy}
        held={held}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (!waiting) popup.triggerKeyDown(event);
        }}
        className="shrink-0"
      >
        {label}
        <PopupChevron open={open} />
      </Button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={label}
          aria-describedby={note ? `${id}-note` : undefined}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={popup.onKeyDown}
        >
          {note ? (
            <p id={`${id}-note`} role="presentation" className={`${MENU_LABEL} !px-2.5 !pt-1.5`}>
              {note}
            </p>
          ) : null}
          <MenuItems items={items} trigger={trigger} onChosen={() => setOpen(false)} />
        </div>
      ) : null}
    </>
  );
}
