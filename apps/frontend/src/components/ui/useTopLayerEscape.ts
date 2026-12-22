'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** The open popups, innermost last. Escape belongs to the top one only. */
const stack: symbol[] = [];

/**
 * Let an open popup own Escape before anything behind it. Captured on the window, because in
 * Chromium a pointer press can leave focus on the trigger, outside the panel's key handler.
 */
export function useTopLayerEscape(
  open: boolean,
  close: () => void,
  triggerRef: RefObject<HTMLElement | null>,
) {
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    if (!open) return;
    const token = Symbol('popup');
    stack.push(token);
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.isComposing || event.keyCode === 229) return;
      if (stack.at(-1) !== token) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      closeRef.current();
      triggerRef.current?.focus();
    }
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      const index = stack.lastIndexOf(token);
      if (index >= 0) stack.splice(index, 1);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [open, triggerRef]);
}
