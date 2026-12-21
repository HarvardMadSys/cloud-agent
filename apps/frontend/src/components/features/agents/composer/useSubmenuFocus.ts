import { useEffect, useRef, type RefObject } from 'react';

/** Where focus starts in a submenu: its search field, else its first switch, else Back. */
function startOf(menu: HTMLElement): HTMLElement | null {
  return (
    menu.querySelector<HTMLElement>('input[type="search"]') ??
    menu.querySelector<HTMLElement>('[role="switch"]') ??
    menu.querySelector<HTMLElement>('button')
  );
}

/**
 * Keeps focus inside the + menu's open submenu, where Escape works.
 *
 * Opening one focuses `startOf` it. A list still loading then has only Back,
 * so focus moves on once the list is there, unless the user has moved it. An
 * update that removes the focused control sends focus to `startOf` again.
 */
export function useSubmenuFocus(
  menuRef: RefObject<HTMLElement | null>,
  submenu: string | null,
  loading: boolean,
) {
  const opened = useRef<string | null>(null);
  const focused = useRef<HTMLElement | null>(null);
  /** Back, while it has focus only because the list was loading. */
  const waiting = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const menu = menuRef.current;
    if (!submenu || !menu) return;
    const onFocusIn = (event: FocusEvent) => {
      focused.current = event.target as HTMLElement;
    };
    // Another window taking focus leaves Back the page's active element.
    const onFocusOut = () => {
      if (document.activeElement !== waiting.current) waiting.current = null;
    };
    menu.addEventListener('focusin', onFocusIn);
    menu.addEventListener('focusout', onFocusOut);
    return () => {
      menu.removeEventListener('focusin', onFocusIn);
      menu.removeEventListener('focusout', onFocusOut);
      focused.current = null;
      waiting.current = null;
    };
  }, [menuRef, submenu]);

  // After every render: the lists' updates all arrive as one.
  useEffect(() => {
    const menu = menuRef.current;
    const opening = opened.current !== submenu;
    opened.current = submenu;
    if (!submenu || !menu) return;
    const active = document.activeElement;
    const lost =
      focused.current !== null &&
      !focused.current.isConnected &&
      (active === null || active === document.body);
    const loaded = !loading && waiting.current !== null;
    if (!opening && !lost && !loaded) return;
    const start = startOf(menu);
    start?.focus();
    waiting.current = loading && start?.matches('button:not([role="switch"])') ? start : null;
  });
}
