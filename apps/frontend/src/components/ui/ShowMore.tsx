'use client';

import { useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';

import { buttonClass } from './Button';

const LOOK = {
  /** Words alone, after a text or inside a line. */
  text: 'ui-press-wide inline-flex min-h-7 items-center rounded font-sans text-[12px] font-medium text-secondary ready:hover:text-foreground [@media(pointer:coarse)]:min-h-11',
  /** A bordered button, which ends a list. */
  button: buttonClass('secondary'),
  /** The same, small. */
  compact: buttonClass('secondary', 'compact'),
  /** The list's last row, all of it the button. `className` gives its height, inset and text. */
  row: '-outline-offset-2 flex w-full items-center text-left font-medium text-secondary transition-colors ready:hover:bg-surface-hover ready:hover:text-foreground motion-reduce:transition-none [@media(pointer:coarse)]:min-h-11',
};

/** Focuses the first row of `list` that is not one of `old`, unless the reader went elsewhere. */
function focusNewRow(list: HTMLElement, old: Element[]) {
  if (document.activeElement && document.activeElement !== document.body) return;
  const row = [...list.children].find((child) => !old.includes(child));
  if (!(row instanceof HTMLElement)) return;
  if (row.tabIndex < 0) row.tabIndex = -1;
  row.focus();
}

/**
 * The button that shows more of a list or a text, or less of it again. The caller gives its words.
 * The focus stays on it while more is read. When the last press takes it away, the focus goes to
 * the first row that press added to `list`.
 */
export function ShowMore({
  open,
  controls,
  busy,
  list,
  look = 'text',
  onClick,
  className = '',
  children,
}: {
  /** Whether the rest is shown, for a button that also folds it again. */
  open?: boolean;
  /** The id of what it opens. */
  controls?: string;
  /** More is being read: a press does nothing, and the focus stays. */
  busy?: boolean;
  /** The list whose children are the rows. */
  list?: RefObject<HTMLElement | null>;
  look?: keyof typeof LOOK;
  onClick: () => void;
  className?: string;
  children: ReactNode;
}) {
  const button = useRef<HTMLButtonElement>(null);
  /** The list and its rows as they were when the button was last pressed. */
  const pressed = useRef<{ in: HTMLElement; rows: Element[] } | null>(null);

  // A layout effect ends before its element is taken away, while that still has the focus.
  useLayoutEffect(() => {
    const own = button.current;
    return () => {
      const before = pressed.current;
      if (!before || document.activeElement !== own) return;
      queueMicrotask(() => focusNewRow(before.in, before.rows));
    };
  }, []);

  return (
    <button
      ref={button}
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      aria-disabled={busy}
      onClick={() => {
        if (busy) return;
        const shown = list?.current;
        pressed.current = shown ? { in: shown, rows: [...shown.children] } : null;
        onClick();
      }}
      className={`ui-focus-ring ui-button-held ${LOOK[look]} ${className}`.trimEnd()}
    >
      {children}
    </button>
  );
}
