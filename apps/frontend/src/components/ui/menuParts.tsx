import type { ForwardedRef } from 'react';
import { MENU_POSITIONED, MENU_SURFACE } from './menuStyles';

export const POPUP_CLASS = `${MENU_SURFACE} ${MENU_POSITIONED} w-max`;

/** The accessible name of a menu: its control's own label. */
export function menuName(
  node: HTMLButtonElement | HTMLInputElement,
  ariaLabel?: string,
): string | undefined {
  const labels = [...(node.labels ?? [])].map((label) => label.textContent?.trim() ?? '');
  return ariaLabel ?? (labels.join(' ') || undefined);
}

export function assignRef<E>(ref: ForwardedRef<E> | undefined, node: E | null) {
  if (typeof ref === 'function') ref(node);
  else if (ref) ref.current = node;
}
