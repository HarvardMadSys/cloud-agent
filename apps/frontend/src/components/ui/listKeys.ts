import type { KeyboardEvent } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';

interface KeyPress {
  key: string;
  altKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
}

interface StepOptions {
  /** Past an end, go on from the other one, as menus and tabs do. A list to search stops there. */
  wrap?: boolean;
  /** The arrows that move: up and down unless given. */
  arrows?: 'vertical' | 'horizontal' | 'both';
}

const STEPS: Partial<Record<string, { by: 1 | -1; axis: 'vertical' | 'horizontal' }>> = {
  ArrowDown: { by: 1, axis: 'vertical' },
  ArrowUp: { by: -1, axis: 'vertical' },
  ArrowRight: { by: 1, axis: 'horizontal' },
  ArrowLeft: { by: -1, axis: 'horizontal' },
};

/**
 * The item an arrow key, Home or End goes to from item `at`, or null for a key that moves nothing.
 * With no current item (`at` is -1) an arrow starts at the end it comes from.
 */
export function stepTarget(
  { key, altKey, ctrlKey, metaKey }: KeyPress,
  at: number,
  count: number,
  { wrap = false, arrows = 'vertical' }: StepOptions = {},
): number | null {
  if (count === 0) return null;
  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;
  const step = STEPS[key];
  if (!step || (arrows !== 'both' && arrows !== step.axis)) return null;
  // Sideways with a modifier is the browser's Back and Forward.
  if (step.axis === 'horizontal' && (altKey || ctrlKey || metaKey)) return null;
  const [start, end] = step.by > 0 ? [0, count - 1] : [count - 1, 0];
  if (at < 0) return start;
  if (at === end) return wrap ? start : end;
  return Math.min(count - 1, Math.max(0, at + step.by));
}

/**
 * Moves focus among `items` with the arrow keys, Home and End, and says whether the key was one of
 * them. A text field keeps Home and End for its caret. `field` is the search field over a list,
 * which the up arrow goes back to from the first item.
 */
export function moveFocusAmong(
  event: KeyboardEvent<HTMLElement>,
  items: Iterable<HTMLElement>,
  { wrap, field }: { wrap?: boolean; field?: HTMLElement | null } = {},
): boolean {
  if (event.defaultPrevented || isComposingText(event.nativeEvent)) return false;
  const { key, target } = event;
  if (target instanceof HTMLInputElement && (key === 'Home' || key === 'End')) return false;
  const rows = [...items];
  const at = rows.indexOf(document.activeElement as HTMLElement);
  const next = stepTarget(event, at, rows.length, { wrap });
  const goal = field && key === 'ArrowUp' && at <= 0 ? field : next === null ? null : rows[next];
  if (!goal) return false;
  event.preventDefault();
  goal.focus();
  return true;
}
