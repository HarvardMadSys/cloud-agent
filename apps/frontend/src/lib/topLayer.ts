/**
 * Draws `element` in the browser's top layer: over the whole page and placed against the window,
 * whatever is moving or cut around it. Returns what takes it out again.
 */
export function raise(element: HTMLElement): () => void {
  if (typeof element.showPopover !== 'function') return () => {};
  element.popover = 'manual';
  if (element.isConnected && !element.matches(':popover-open')) element.showPopover();
  return () => {
    if (element.isConnected && element.matches(':popover-open')) element.hidePopover();
  };
}
