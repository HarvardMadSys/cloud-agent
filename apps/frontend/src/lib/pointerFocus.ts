import type { FocusEvent } from 'react';

/**
 * Keeps the focus ring off a control that a click focused: Chromium and Safari draw it there as
 * soon as the reader presses any key.
 *
 * Spread these handlers on a container. A control that takes focus without matching
 * `:focus-visible` is marked `data-pointer-focus` until it loses focus, and `controls.css` draws no
 * ring on it.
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
