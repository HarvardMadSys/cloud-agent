'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** A mouse or trackpad is the device's main pointer: no on-screen keyboard. */
function pointsFinely(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(pointer: fine)').matches;
}

/**
 * Put the caret in `box` once, when New task has `loaded`, so it can be typed
 * into straight away, after any draft it restored.
 *
 * Only where the main pointer is fine. On a touch screen focus opens the
 * on-screen keyboard, which covers half the page before its owner has read
 * it, and a phone's browser may refuse focus nobody tapped for anyway. Nor
 * when focus has moved since the page opened: a menu that opened for a
 * returning draft, or a control the owner reached first. What had focus as
 * the page opened is how the owner arrived: Chromium leaves focus on the
 * sidebar link it clicked, which stays mounted through the client-side
 * navigation. Nor when the box is `locked` as the page loads (GitHub
 * unavailable): the recheck that unlocks it may come long after, when the
 * caret and the scroll that focus brings would move the page under its owner.
 */
export function useFocusOnArrival(
  box: RefObject<HTMLTextAreaElement>,
  { loaded, locked }: { loaded: boolean; locked: boolean },
) {
  const done = useRef(false);
  // Read the first time this runs, while the page is still loading.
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
