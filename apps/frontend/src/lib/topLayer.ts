import { stopEntrances } from '@/lib/motion';

/** What is raised, lowest first. */
const raised = new Set<HTMLElement>();

const isOpen = (element: HTMLElement) => element.matches(':popover-open');

function bringToFront(element: HTMLElement) {
  if (isOpen(element)) element.hidePopover();
  element.showPopover();
}

/**
 * Draws `element` in the browser's top layer: over the whole page and what was raised before it,
 * and placed against the window, whatever is moving or cut around it. Returns what takes it out
 * again.
 */
export function raise(element: HTMLElement): () => void {
  if (typeof element.showPopover !== 'function') return () => {};
  for (const one of raised) if (!one.isConnected) raised.delete(one);
  element.popover = 'manual';
  raised.delete(element);
  if (element.isConnected) {
    raised.add(element);
    bringToFront(element);
  }
  return () => {
    raised.delete(element);
    if (element.isConnected && isOpen(element)) element.hidePopover();
  };
}

/**
 * Raises again what the browser has taken out of the top layer, as it does when React moves a row
 * and the menu open in it to another place in its list. What was over it stays over it.
 */
export function keepRaised(): void {
  let fell = false;
  for (const element of raised) {
    if (!element.isConnected) continue;
    const moved = !isOpen(element);
    fell ||= moved;
    if (fell) bringToFront(element);
    if (moved) stopEntrances(element);
  }
}
