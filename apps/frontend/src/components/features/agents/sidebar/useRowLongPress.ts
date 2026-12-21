import { useEffect, useRef, type MouseEvent, type PointerEvent, type TouchEvent } from 'react';

/** How long a finger rests on a row before its menu opens. */
export const LONG_PRESS_MS = 500;
/** How long after the press ends a click still counts as the press's own. */
const CLICK_WINDOW_MS = 400;
/** How far it may drift first: a larger move is a scroll. */
const MOVE_TOLERANCE_PX = 10;

/**
 * Where a row shows More at all times: in the narrow drawer and on a touch
 * screen. The same conditions as the row's `max-md:` and
 * `[@media(pointer:coarse)]:` classes.
 */
const COMPACT_ROWS = 'not all and (min-width: 768px), (pointer: coarse)';
function compactRows(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia(COMPACT_ROWS).matches;
}

/**
 * A long press on a sidebar row with a finger or a pen opens the row's menu,
 * the touch counterpart of the More a mouse finds on hover. It is armed only
 * where the row shows More at all times (`compactRows`): on a wide screen
 * with a fine pointer, a touch or pen press behaves as it always did, and More
 * shows on hover and keyboard focus.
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
  const release = useRef<number | undefined>(undefined);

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
  function end() {
    cancel();
    // The click of a lifted finger comes at once, or never. Forget the press
    // soon after, so a later click with no pointerdown before it is a click.
    window.clearTimeout(release.current);
    if (fired.current) {
      release.current = window.setTimeout(() => {
        fired.current = false;
      }, CLICK_WINDOW_MS);
    }
  }
  useEffect(
    () => () => {
      cancel();
      window.clearTimeout(release.current);
    },
    [],
  );

  return {
    handlers: {
      onPointerDown(event: PointerEvent<HTMLElement>) {
        cancel();
        window.clearTimeout(release.current);
        fired.current = false;
        touch.current = event.pointerType !== 'mouse' && compactRows();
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
      onPointerUp: end,
      onPointerCancel: end,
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
