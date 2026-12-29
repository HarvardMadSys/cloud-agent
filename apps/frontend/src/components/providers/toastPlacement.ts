'use client';

import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { safeInset } from '@/lib/windowEdges';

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
  // On a phone the app's header is above the workspace, and the task list can take the workspace's
  // place: the row they share is measured, which is there either way.
  const page = document.querySelector(WORKSPACE)?.parentElement?.getBoundingClientRect();
  return MARGIN_PX + Math.max(0, page?.top ?? safeInset('top'));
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
 * Stops the toasts' timers while the pointer is on one. It is read from the page at each move
 * rather than from enter and leave events: a toast dismissed under the pointer sends no leave, and
 * every later toast would then stay for good. Focus is left to the toasts that have a button
 * (`ActionToast`): the library adds the length of a pause to a toast shown again during it too.
 */
export function useHeldTimers(
  list: RefObject<HTMLElement | null>,
  shown: boolean,
  timers: { startPause: () => void; endPause: () => void },
) {
  const latest = useRef(timers);
  latest.current = timers;
  const [held, setHeld] = useState(false);
  useLayoutEffect(() => {
    if (!shown) return undefined;
    // After the event, when the page answers `:hover` for the new place.
    const read = () => queueMicrotask(() => setHeld(list.current?.matches(':hover') ?? false));
    document.addEventListener('pointerover', read);
    document.addEventListener('pointerout', read);
    return () => {
      document.removeEventListener('pointerover', read);
      document.removeEventListener('pointerout', read);
      setHeld(false);
    };
  }, [shown, list]);
  // From an effect, so `endPause` comes from a render that knows of the pause.
  useLayoutEffect(() => {
    if (!held) return undefined;
    latest.current.startPause();
    return () => latest.current.endPause();
  }, [held]);
}
