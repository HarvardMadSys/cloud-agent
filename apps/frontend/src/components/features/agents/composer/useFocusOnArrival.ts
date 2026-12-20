'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** A mouse or trackpad is the device's main pointer: no on-screen keyboard. */
function pointsFinely(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(pointer: fine)').matches;
}

/**
 * Put the caret in `box` once, the first time it is `ready`, so New task can
 * be typed into straight away, after any draft it restored.
 *
 * Only where the main pointer is fine. On a touch screen focus opens the
 * on-screen keyboard, which covers half the page before its owner has read
 * it, and a phone's browser may refuse focus nobody tapped for anyway. Nor
 * when something else already has focus: a menu that opened for a returning
 * draft, or a control the owner reached first.
 */
export function useFocusOnArrival(box: RefObject<HTMLTextAreaElement>, ready: boolean) {
  const done = useRef(false);
  useEffect(() => {
    if (done.current || !ready) return;
    done.current = true;
    const element = box.current;
    const active = document.activeElement;
    if (!element || (active && active !== document.body) || !pointsFinely()) return;
    element.focus();
    element.setSelectionRange(element.value.length, element.value.length);
  }, [box, ready]);
}
