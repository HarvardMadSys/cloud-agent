'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** A mouse or trackpad is the device's main pointer: no on-screen keyboard. */
function pointsFinely(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(pointer: fine)').matches;
}

/**
 * Put the caret in `box` as New task opens, after any text in it. Not on a touch screen, where
 * focus opens the on-screen keyboard; not in a box that is `locked` then, since the recheck that
 * unlocks it may come long after; and not when the caret is in it already (`useTypedTask`).
 */
export function useFocusOnArrival(box: RefObject<HTMLTextAreaElement>, locked: boolean) {
  const done = useRef(false);
  useEffect(() => {
    if (done.current) return;
    done.current = true;
    const element = box.current;
    if (locked || !element || document.activeElement === element || !pointsFinely()) return;
    element.focus();
    element.setSelectionRange(element.value.length, element.value.length);
  }, [box, locked]);
}
