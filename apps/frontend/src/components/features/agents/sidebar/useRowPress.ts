import { useEffect, type RefObject } from 'react';
import { holdPresses } from '@/lib/heldPress';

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
 * each other as they load and as tasks go on (`useSidebarRowMotion`).
 */
export function useRowPress(list: RefObject<HTMLElement | null>): void {
  useEffect(() => (list.current ? holdPresses(list.current, pressedLink) : undefined), [list]);
}
