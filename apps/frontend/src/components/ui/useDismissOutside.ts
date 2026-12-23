'use client';

import { useEffect, useRef, type RefObject } from 'react';

/**
 * Closes a popup on a press, or on focus, anywhere but in `inside`: its own parts and what opened
 * it. Focus stays where it went. A label counts as its control, which its click reaches.
 */
export function useDismissOutside(
  open: boolean,
  inside: readonly RefObject<HTMLElement | null>[],
  close: () => void,
  /** `focus: false` is for a panel that stays open while another field has focus. */
  { focus = true }: { focus?: boolean } = {},
) {
  const latest = useRef({ inside, close });
  latest.current = { inside, close };

  useEffect(() => {
    if (!open) return;
    const holds = (node: Node | null) =>
      latest.current.inside.some((part) => part.current?.contains(node));
    function outside({ target }: Event) {
      if (!(target instanceof Node) || holds(target)) return;
      const label = target instanceof Element ? target.closest('label') : null;
      if (label?.control && holds(label.control)) return;
      latest.current.close();
    }
    // Captured, so a control that keeps its presses to itself still closes the popup.
    document.addEventListener('pointerdown', outside, true);
    if (focus) document.addEventListener('focusin', outside);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside);
    };
  }, [open, focus]);
}
