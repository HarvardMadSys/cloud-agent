/** Whether the control that had the focus is gone, and the focus with it. */
export const focusLost = () =>
  document.activeElement === null || document.activeElement === document.body;

/**
 * Focuses the box that ticks every row under `from`, or where there is no row the page's title, if
 * that takes the focus, or else its search.
 */
export function focusListStart(from: HTMLElement | null) {
  const list = from?.parentElement;
  const page = from?.closest('section, main') ?? list;
  const all = 'thead input[type="checkbox"]:enabled';
  const start =
    list?.querySelector<HTMLElement>(all) ??
    page?.querySelector<HTMLElement>(all) ??
    page?.querySelector<HTMLElement>('h1[tabindex]') ??
    page?.querySelector<HTMLElement>('[data-search-field] input');
  start?.focus();
}
