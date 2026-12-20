// The parts a Select's menu and a SuggestionInput's list share: the chosen
// option's check mark, the popup's classes, the list's accessible name, and
// forwarding the control's ref.

import type { ForwardedRef } from 'react';
import { MENU_POSITIONED, MENU_SURFACE } from './menuStyles';

export function Check() {
  return (
    <svg
      aria-hidden
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      className="h-4 w-4 shrink-0"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m5 10 3 3 7-7" />
    </svg>
  );
}

/** The panel of a portalled menu, positioned by the shared anchored popover. */
export const POPUP_CLASS = `${MENU_SURFACE} ${MENU_POSITIONED} w-max`;

/** The accessible name of a menu: its control's own label. */
export function menuName(
  node: HTMLButtonElement | HTMLInputElement,
  ariaLabel?: string,
): string | undefined {
  const labels = [...(node.labels ?? [])].map((label) => label.textContent?.trim() ?? '');
  return ariaLabel ?? (labels.join(' ') || undefined);
}

export function assignRef<E>(ref: ForwardedRef<E>, node: E | null) {
  if (typeof ref === 'function') ref(node);
  else if (ref) ref.current = node;
}
