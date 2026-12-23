import { useEffect, type RefObject } from 'react';

/** How far a mouse may drift during a press that is still meant for one row. */
const STILL_PX = 4;

/**
 * The link a press is for. The open task's row has nowhere to go, so while it slides over another
 * the press is for the one it covers.
 */
function pressedLink({ target, clientX, clientY }: PointerEvent): Element | null {
  const link = target instanceof Element ? target.closest('a') : null;
  if (!link?.matches('[aria-current]')) return link;
  const covered = document
    .elementsFromPoint(clientX, clientY)
    .find((node) => node.matches('[data-flip-key] > a:not([aria-current])'));
  return covered ?? link;
}

/**
 * Opens the row that was pressed although the list moves under the pointer: its rows slide past
 * each other as they load and as tasks go on (`useSidebarRowMotion`). The browser gives a click
 * whose row went before the release to neither row, or for a finger to the one that came. A reader
 * who moves the mouse off the row or turns the wheel before letting go still opens nothing.
 */
export function useRowPress(list: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const root = list.current;
    if (!root) return undefined;
    let pressed: { link: Element; x: number; y: number; drift: number } | null = null;
    const press = (event: PointerEvent) => {
      const link = pressedLink(event);
      // A finger that drifted too far for a tap has no click.
      const drift = event.pointerType === 'touch' ? Infinity : STILL_PX;
      pressed = link && { link, x: event.clientX, y: event.clientY, drift };
    };
    const scrolled = () => {
      pressed = null;
    };
    const click = (event: MouseEvent) => {
      const was = pressed;
      pressed = null;
      // A click from the keyboard (`detail` 0) has no press.
      if (!was?.link.isConnected || event.detail === 0) return;
      if (was.link.contains(event.target as Node)) return;
      if (Math.hypot(event.clientX - was.x, event.clientY - was.y) > was.drift) return;
      event.preventDefault();
      event.stopPropagation();
      was.link.dispatchEvent(new MouseEvent('click', event));
    };
    root.addEventListener('pointerdown', press, true);
    root.addEventListener('wheel', scrolled, { passive: true });
    root.addEventListener('click', click, true);
    return () => {
      root.removeEventListener('pointerdown', press, true);
      root.removeEventListener('wheel', scrolled);
      root.removeEventListener('click', click, true);
    };
  }, [list]);
}
