import type { FocusEvent } from 'react';

/**
 * Keeps the focus ring off a control that a click focused.
 *
 * A click leaves focus on the link or button it pressed, without a ring.
 * Chromium and Safari then draw the ring on that control as soon as the reader
 * presses any key, Page Down or Escape on the page beside it included, so a
 * sidebar row the reader only clicked turned red. Firefox does not.
 *
 * Spread these handlers on a container. A control in it that takes focus
 * without matching `:focus-visible`, as a click focuses it, is marked
 * `data-pointer-focus` until it loses focus, and the shared focus styles in
 * `globals.css` draw no ring on a marked control. Focus from the keyboard
 * matches `:focus-visible` from the start, is never marked and keeps its ring.
 */
export const quietPointerFocus = {
  onFocus(event: FocusEvent<HTMLElement>) {
    const target = event.target;
    if (target instanceof HTMLElement && !focusVisible(target)) {
      target.dataset.pointerFocus = '';
    }
  },
  onBlur(event: FocusEvent<HTMLElement>) {
    if (event.target instanceof HTMLElement) delete event.target.dataset.pointerFocus;
  },
};

function focusVisible(element: HTMLElement): boolean {
  try {
    return element.matches(':focus-visible');
  } catch {
    // A browser that cannot tell has no `:focus-visible` rings to quiet.
    return true;
  }
}
