'use client';

import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW_DESTRUCTIVE } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';

/**
 * A connection's More button and its menu, which holds Delete. Delete cannot
 * be undone, so it is kept apart from Edit and Disable, in the error colour,
 * and choosing it opens the card's confirmation: nothing is sent before
 * Confirm. Choosing gives focus back to More, as closing the menu does.
 */
export function ConnectionMoreMenu({
  name,
  focus,
  busy,
  onDelete,
}: {
  /** The connection's name, which the button's label says. */
  name: string;
  /** The button's `data-focus`, for focus to come back to once the card is drawn anew. */
  focus: string;
  /** Another action on the card is running: the button waits, as the others do. */
  busy: boolean;
  onDelete: () => void;
}) {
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
    placement: { gap: 4, width: 176, preferredHeight: 80, maxHeight: 200 },
  });
  const label = t('connections.more', { name });

  return (
    <>
      <button
        ref={trigger}
        type="button"
        data-focus={focus}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) setOpen((current) => !current);
        }}
        onKeyDown={(event) => {
          if (!busy) popup.triggerKeyDown(event);
        }}
        className="ui-button ui-button-secondary min-h-11 min-w-11 px-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
      >
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
          <circle cx="5" cy="12" r="1.75" />
          <circle cx="12" cy="12" r="1.75" />
          <circle cx="19" cy="12" r="1.75" />
        </svg>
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
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW_DESTRUCTIVE}
            onClick={() => {
              setOpen(false);
              trigger.current?.focus();
              onDelete();
            }}
          >
            <svg
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.7}
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4.5 7h15m-10 4v6m5-6v6M6.5 7l.9 13h9.2l.9-13M9.5 7V4h5v3"
              />
            </svg>
            {t('connections.delete')}
          </button>
        </div>
      ) : null}
    </>
  );
}
