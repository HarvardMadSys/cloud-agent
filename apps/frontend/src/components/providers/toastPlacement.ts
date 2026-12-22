'use client';

import { useLayoutEffect, useRef, useState, type RefObject } from 'react';

/** Between two toasts, and between the first and what it stands under, in px. */
export const TOAST_GAP_PX = 8;
/** From the top of a page that has no header of its own, in px. */
const MARGIN_PX = 16;

/** The part of the window a page is drawn in, and a task page's header in it. */
const WORKSPACE = '#agents-workspace';
const PAGE_HEADER = `${WORKSPACE} .agent-conversation-header`;

/** Where the first toast stands: under the page's header, or near the top of the page. */
function topOfToasts(): number {
  const header = document.querySelector(PAGE_HEADER)?.getBoundingClientRect();
  if (header?.height) return Math.max(MARGIN_PX, header.bottom + TOAST_GAP_PX);
  // On a phone the app's header is above the workspace.
  const page = document.querySelector(WORKSPACE)?.getBoundingClientRect();
  return MARGIN_PX + Math.max(0, page?.top ?? 0);
}

/**
 * `topOfToasts`, kept while there is a toast to place: the page under it can
 * change, as when a fork that is ready opens, and a header takes one row or
 * two as its width changes.
 */
export function useToastTop(shown: boolean): number {
  const [top, setTop] = useState(MARGIN_PX);
  useLayoutEffect(() => {
    if (!shown) return undefined;
    const place = () => setTop(topOfToasts());
    place();
    window.addEventListener('resize', place);
    const sizes = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(place);
    const watch = () => {
      sizes?.disconnect();
      for (const node of document.querySelectorAll(`${WORKSPACE}, ${PAGE_HEADER}`))
        sizes?.observe(node);
    };
    // Another page is another child of the workspace, with a header of its own.
    const pages = new MutationObserver(watch);
    const workspace = document.querySelector(WORKSPACE);
    if (workspace) pages.observe(workspace, { childList: true });
    watch();
    return () => {
      window.removeEventListener('resize', place);
      sizes?.disconnect();
      pages.disconnect();
    };
  }, [shown]);
  return top;
}

/**
 * Stops the toasts' timers while the pointer or the focus is on one. It is
 * read from the page at each change rather than from enter and leave events: a
 * toast dismissed under the pointer sends no leave, and every later toast
 * would then stay for good.
 */
export function useHeldTimers(
  list: RefObject<HTMLElement | null>,
  shown: boolean,
  timers: { startPause: () => void; endPause: () => void },
) {
  const latest = useRef(timers);
  latest.current = timers;
  useLayoutEffect(() => {
    if (!shown) return undefined;
    let held = false;
    const hold = (now: boolean) => {
      if (now === held) return;
      held = now;
      if (now) latest.current.startPause();
      else latest.current.endPause();
    };
    const read = () => {
      const toasts = list.current;
      hold(!!toasts && (toasts.matches(':hover') || toasts.contains(document.activeElement)));
    };
    const events = ['pointerover', 'pointerout', 'focusin', 'focusout'] as const;
    // After the event, when the page knows where the focus went.
    const later = () => queueMicrotask(read);
    for (const event of events) document.addEventListener(event, later);
    return () => {
      for (const event of events) document.removeEventListener(event, later);
      hold(false);
    };
  }, [shown, list]);
}
