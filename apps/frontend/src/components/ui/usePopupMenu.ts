'use client';

import { useLayoutEffect, useRef, type KeyboardEvent, type RefObject } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { useAnchoredPopover, type AnchoredPopoverOptions } from './anchoredPopover';
import { moveFocusAmong } from './listKeys';
import { useDismissOutside } from './useDismissOutside';
import { useTopLayerEscape } from './useTopLayerEscape';

const ITEM =
  '[role="menuitem"]:not(:disabled), [role="menuitemradio"]:not(:disabled), [role="menuitemcheckbox"]:not(:disabled)';

/** The rows of a menu that can be chosen. */
export function menuRows(menu: HTMLElement | null): HTMLElement[] {
  return menu ? [...menu.querySelectorAll<HTMLElement>(ITEM)] : [];
}

/** Where a menu opens: `menu` is the panel itself, with no row highlighted. */
type InitialFocus = 'first' | 'last' | 'selected' | 'menu';

function startOf(menu: HTMLElement | null, initial: InitialFocus): HTMLElement | null | undefined {
  if (initial === 'menu') return menu;
  const rows = menuRows(menu);
  if (initial === 'last') return rows.at(-1);
  const checked = menu?.querySelector<HTMLElement>(
    '[role="menuitemradio"][aria-checked="true"], [role="menuitemcheckbox"][aria-checked="true"]',
  );
  return initial === 'selected' && checked ? checked : rows[0];
}

/**
 * Keeps focus in an open menu whose focused row goes with an update: the next row that is left
 * takes it, then the one before, and with none left the trigger.
 */
function useKeptFocus(
  open: boolean,
  menuRef: RefObject<HTMLElement | null>,
  triggerRef: RefObject<HTMLElement | null>,
) {
  /** The row with the focus, among the rows of that moment. */
  const last = useRef<{ row: HTMLElement; rows: HTMLElement[] } | null>(null);
  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!open || !menu) return undefined;
    const keep = ({ target }: FocusEvent) => {
      const rows = menuRows(menu);
      last.current = rows.includes(target as HTMLElement)
        ? { row: target as HTMLElement, rows }
        : null;
    };
    menu.addEventListener('focusin', keep);
    return () => {
      last.current = null;
      menu.removeEventListener('focusin', keep);
    };
  }, [open, menuRef]);
  useLayoutEffect(() => {
    if (!open || !last.current || last.current.row.isConnected) return;
    const { row, rows } = last.current;
    last.current = null;
    if (document.activeElement !== document.body) return;
    const left = menuRows(menuRef.current);
    const at = rows.indexOf(row);
    const next = [...rows.slice(at + 1), ...rows.slice(0, at).reverse()].find((item) =>
      left.includes(item),
    );
    (next ?? left[0] ?? triggerRef.current)?.focus();
  });
}

/**
 * The keyboard, dismissal and placement contract every popup menu shares. Escape closes only this
 * menu and refocuses its trigger; Tab closes it and resumes the tab order from the trigger; a
 * press or focus outside closes it without taking focus back.
 */
export function usePopupMenu({
  open,
  onOpenChange,
  triggerRef,
  menuRef,
  submenuRef,
  placement,
  initialFocus = 'first',
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  triggerRef: RefObject<HTMLElement | null>;
  menuRef: RefObject<HTMLElement | null>;
  /** A panel beside the menu that counts as part of it. It has its own keys. */
  submenuRef?: RefObject<HTMLElement | null>;
  placement?: AnchoredPopoverOptions;
  initialFocus?: InitialFocus;
}) {
  const style = useAnchoredPopover(open, triggerRef, menuRef, placement);
  const placed = style.visibility !== 'hidden';
  const opened = useRef(false);
  /** The end an arrow key on the trigger asked for. */
  const fromTrigger = useRef<'first' | 'last' | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      opened.current = false;
      fromTrigger.current = null;
      return;
    }
    // A browser cannot focus a hidden row, so wait for the placed style.
    if (!placed || opened.current) return;
    opened.current = true;
    // A press beside the rows then leaves focus in the menu, whose keys go on working.
    if (menuRef.current) menuRef.current.tabIndex = -1;
    startOf(menuRef.current, fromTrigger.current ?? initialFocus)?.focus();
  }, [open, placed, initialFocus, menuRef]);

  useKeptFocus(open, menuRef, triggerRef);
  const close = () => onOpenChange(false);
  useDismissOutside(open, [menuRef, triggerRef, ...(submenuRef ? [submenuRef] : [])], close);
  useTopLayerEscape(open, close, triggerRef);

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (isComposingText(event.nativeEvent)) return;
    if (event.key === 'Escape') {
      // Handled by the captured window listener; stop it before React's root.
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (event.key === 'Tab') {
      close();
      triggerRef.current?.focus();
      return;
    }
    moveFocusAmong(event, menuRows(menuRef.current), { wrap: true });
  }

  /** A menu button opens with ArrowDown on its first row and ArrowUp on its last. */
  function triggerKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const end = event.key === 'ArrowUp' ? 'last' : 'first';
    if (open) {
      startOf(menuRef.current, end)?.focus();
      return;
    }
    fromTrigger.current = end;
    onOpenChange(true);
  }

  return { style, onKeyDown, triggerKeyDown };
}
