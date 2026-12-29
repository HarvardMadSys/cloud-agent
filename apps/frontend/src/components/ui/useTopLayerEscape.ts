'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';

/** The open popups, innermost last. Escape belongs to the top one only. */
const stack: { trigger: RefObject<HTMLElement | null> }[] = [];

/** Whether the top popup was opened from `element`, a dialog that then leaves it its keys. */
export function popupOpenIn(element: HTMLElement): boolean {
  return element.contains(stack.at(-1)?.trigger.current ?? null);
}

/**
 * Let an open popup own Escape before anything behind it. Captured on the window, because in
 * Chromium a pointer press can leave focus on the trigger, outside the panel's key handler.
 */
export function useTopLayerEscape(
  open: boolean,
  close: () => void,
  triggerRef: RefObject<HTMLElement | null>,
  /** Where the focus goes then, if not to the trigger. The popup is still on the page. */
  refocus?: () => void,
) {
  const closeRef = useRef(close);
  closeRef.current = close;
  const refocusRef = useRef(refocus);
  refocusRef.current = refocus;
  useEffect(() => {
    if (!open) return;
    const token = { trigger: triggerRef };
    stack.push(token);
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape' || isComposingText(event)) return;
      if (stack.at(-1) !== token) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      closeRef.current();
      if (refocusRef.current) refocusRef.current();
      else triggerRef.current?.focus();
    }
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      const index = stack.lastIndexOf(token);
      if (index >= 0) stack.splice(index, 1);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [open, triggerRef]);
}
