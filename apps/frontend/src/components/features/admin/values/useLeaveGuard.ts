'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

/** What the browser tells of a move between the pages of this tab before it makes it. */
interface Move extends Event {
  navigationType: string;
  destination: { url: string; index: number };
}
interface Pages extends EventTarget {
  currentEntry: { index: number } | null;
}

/** How long a move that was allowed has to begin. */
const LEAVING_MS = 1000;

/** The link that `event` follows in this tab to another page of the app. */
function followedLink(event: MouseEvent): HTMLAnchorElement | null {
  if (event.defaultPrevented || event.button !== 0) return null;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
  if (!(link instanceof HTMLAnchorElement) || link.origin !== window.location.origin) return null;
  return (link.target && link.target !== '_self') || link.hasAttribute('download') ? null : link;
}

/**
 * Asks before the administrator leaves an editor whose changes are not saved: through a link, Back
 * or Forward, and, in the browser's own words, by closing or reloading the tab. Links inside the
 * editor, whose address is the page's own, go through.
 */
export function useLeaveGuard(unsaved: boolean) {
  /** Goes where the administrator was going. Null while nobody is leaving. */
  const [leave, setLeave] = useState<(() => void) | null>(null);
  const open = useRef(false);

  useEffect(() => {
    if (!unsaved) return undefined;
    const page = window.location.pathname;
    open.current = false;
    const ask = (go: () => void) =>
      setLeave(() => () => {
        open.current = true;
        // It may come to nothing, and the changes are still here.
        setTimeout(() => (open.current = false), LEAVING_MS);
        setLeave(null);
        go();
      });

    const close = (event: BeforeUnloadEvent) => {
      if (open.current) return;
      event.preventDefault();
      event.returnValue = '';
    };
    // Before the page's own handlers, which would follow the link.
    const press = (event: MouseEvent) => {
      const link = open.current ? null : followedLink(event);
      if (!link || link.pathname === page) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      ask(() => link.click());
    };
    // `popstate` comes after the move, and to the router first. A browser without `navigation`
    // leaves unasked.
    const { navigation } = window as { navigation?: Pages };
    const move = (event: Event) => {
      const { navigationType, destination, cancelable } = event as Move;
      if (open.current || navigationType !== 'traverse' || !cancelable) return;
      if (new URL(destination.url).pathname === page) return;
      const steps = destination.index - (navigation?.currentEntry?.index ?? 0);
      event.preventDefault();
      ask(() => window.history.go(steps));
    };
    window.addEventListener('beforeunload', close);
    document.addEventListener('click', press, true);
    navigation?.addEventListener('navigate', move);
    return () => {
      window.removeEventListener('beforeunload', close);
      document.removeEventListener('click', press, true);
      navigation?.removeEventListener('navigate', move);
    };
  }, [unsaved]);

  const stay = useCallback(() => setLeave(null), []);
  return { leave, stay };
}
