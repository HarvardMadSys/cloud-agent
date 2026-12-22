'use client';

import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';

/**
 * A connection's More button and its menu: Refresh reasoning levels, Disable
 * or Enable, and Delete. An action the connection cannot take now is left
 * out. Delete cannot be undone, so it is last, under a rule, in the error
 * colour; choosing it, or Disable, opens the connection's confirmation, and
 * nothing is sent before Confirm. Choosing gives focus back to More, as
 * closing the menu does.
 */
export function ConnectionMoreMenu({
  name,
  focus,
  busy,
  enabled,
  onToggle,
  onRefresh,
  refreshHint,
  onDelete,
}: {
  /** The connection's name, which the button's label says. */
  name: string;
  /** The button's `data-focus`, for focus to come back to once the card is drawn anew. */
  focus: string;
  /** Another action on the card is running: the button waits, as the others do. */
  busy: boolean;
  /** Whether the connection is enabled, which says what `onToggle` does. */
  enabled: boolean;
  /** Disable an enabled connection, or enable a disabled one; left out where it cannot be. */
  onToggle?: () => void;
  /** Read the provider's reasoning levels again; left out where it cannot be. */
  onRefresh?: () => void;
  /** What a refresh does and costs, as the item's tooltip. */
  refreshHint?: string;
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
    placement: { gap: 4, width: 216, preferredHeight: 150, maxHeight: 240 },
  });
  const label = t('connections.more', { name });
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
        className="ui-icon-button ui-button-ghost ui-ghost-end min-h-8 min-w-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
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
          {onRefresh ? (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              title={refreshHint}
              className={MENU_ROW}
              onClick={choose(onRefresh)}
            >
              {t('connections.refreshEfforts')}
            </button>
          ) : null}
          {onToggle ? (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={MENU_ROW}
              onClick={choose(onToggle)}
            >
              {t(enabled ? 'connections.disable' : 'connections.enable')}
            </button>
          ) : null}
          {onRefresh || onToggle ? <div role="separator" className={MENU_DIVIDER} /> : null}
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW_DESTRUCTIVE}
            onClick={choose(onDelete)}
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
