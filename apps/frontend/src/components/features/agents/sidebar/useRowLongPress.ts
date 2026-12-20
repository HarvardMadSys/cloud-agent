import { useEffect, useRef, type MouseEvent, type PointerEvent, type TouchEvent } from 'react';

/** How long a finger rests on a row before its menu opens. */
export const LONG_PRESS_MS = 500;
/** How far it may drift first: a larger move is a scroll. */
const MOVE_TOLERANCE_PX = 10;

/**
 * A long press on a sidebar row with a finger or a pen opens the row's menu,
 * the touch counterpart of the actions a mouse finds on hover.
 *
 * The press replaces the browser's own long-press menu for the link (Android
 * reports it as `contextmenu`), and lifting the finger neither opens the
 * conversation nor takes focus out of the menu. A mouse is left alone, so a
 * right-click keeps the browser's menu. Scrolling cancels the press: the
 * browser takes the pointer and sends `pointercancel`.
 */
export function useRowLongPress(onLongPress: () => void) {
  const latest = useRef(onLongPress);
  latest.current = onLongPress;
  const timer = useRef<number | undefined>(undefined);
  const start = useRef<{ x: number; y: number } | null>(null);
  const touch = useRef(false);
  const fired = useRef(false);

  function cancel() {
    window.clearTimeout(timer.current);
    timer.current = undefined;
    start.current = null;
  }
  function fire() {
    cancel();
    fired.current = true;
    latest.current();
  }
  useEffect(() => cancel, []);

  return {
    handlers: {
      onPointerDown(event: PointerEvent<HTMLElement>) {
        cancel();
        fired.current = false;
        touch.current = event.pointerType !== 'mouse';
        if (!touch.current || !event.isPrimary) return;
        start.current = { x: event.clientX, y: event.clientY };
        timer.current = window.setTimeout(fire, LONG_PRESS_MS);
      },
      onPointerMove(event: PointerEvent<HTMLElement>) {
        const from = start.current;
        if (!from) return;
        const moved = Math.hypot(event.clientX - from.x, event.clientY - from.y);
        if (moved > MOVE_TOLERANCE_PX) cancel();
      },
      onPointerUp: cancel,
      onPointerCancel: cancel,
      // The mouse events a browser makes from a lifted finger would focus the
      // link, and focus leaving the menu closes it; a click would follow.
      onTouchEnd(event: TouchEvent<HTMLElement>) {
        if (fired.current) event.preventDefault();
      },
      onContextMenu(event: MouseEvent<HTMLElement>) {
        if (!touch.current) return;
        event.preventDefault();
        if (!fired.current) fire();
      },
    },
    /**
     * Cancel the click that ends a long press, once, and say whether this was
     * it. It goes nowhere and reaches nothing above the row, so the phone's
     * drawer, which closes on a click on a link, stays open. A click from the
     * keyboard (`detail` 0) is never one.
     */
    claimClick(event: MouseEvent<HTMLElement>): boolean {
      const ends = fired.current && event.detail !== 0;
      fired.current = false;
      if (!ends) return false;
      event.preventDefault();
      event.stopPropagation();
      return true;
    },
  };
}
