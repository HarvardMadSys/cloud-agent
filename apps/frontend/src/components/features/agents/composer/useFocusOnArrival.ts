'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** A mouse or trackpad is the device's main pointer: no on-screen keyboard. */
function pointsFinely(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(pointer: fine)').matches;
}

/**
 * Put the caret in `box` once, when New task has `loaded`. Not on a touch screen, where focus opens
 * the on-screen keyboard; not when focus has moved since the page opened; and not when the box is
 * `locked` then, since the recheck that unlocks it may come long after.
 */
export function useFocusOnArrival(
  box: RefObject<HTMLTextAreaElement>,
  { loaded, locked }: { loaded: boolean; locked: boolean },
) {
  const done = useRef(false);
  // Chromium leaves focus on the sidebar link that opened the page, so that is no move.
  const openedWith = useRef<Element | null>();
  useEffect(() => {
    if (done.current) return;
    if (openedWith.current === undefined) openedWith.current = document.activeElement;
    if (!loaded) return;
    done.current = true;
    const element = box.current;
    const active = document.activeElement;
    const moved = active && active !== document.body && active !== openedWith.current;
    if (locked || !element || moved || !pointsFinely()) return;
    element.focus();
    element.setSelectionRange(element.value.length, element.value.length);
  }, [box, loaded, locked]);
}
