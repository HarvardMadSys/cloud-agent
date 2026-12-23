'use client';

import { forwardRef, type HTMLAttributes } from 'react';

/**
 * What scrolls on its own: a pane, a sidebar, a menu, the body of a dialog. It stretches and
 * springs back at its ends where the system does that, and does not hand the scroll on to what is
 * behind it. `overscroll-none` would take the stretch away.
 *
 * The page itself (`#agents-workspace`) stretches without it. Nothing behind it scrolls, and there
 * the class makes Chrome count the side panes' slide as a layout shift.
 *
 * A box of limited height inside a page (`max-h-*`) does not use it: past its end the wheel goes on
 * scrolling the page.
 */
export const SCROLL_AREA = 'overflow-y-auto overscroll-y-contain';

/** The same, sideways too: a file, a tree of long names. */
export const SCROLL_AREA_BOTH = 'overflow-auto overscroll-contain';

/** The ring of a scrolling element that takes focus, inside its edge so that nothing cuts it. */
export const SCROLL_FOCUS =
  'focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus';

/**
 * A scrolling part of the page. With a `label` it is a named region in the tab order, so that the
 * keyboard can scroll it; without one, what it holds has to take focus.
 */
export const ScrollArea = forwardRef<
  HTMLDivElement,
  Omit<HTMLAttributes<HTMLDivElement>, 'aria-label' | 'tabIndex'> & {
    label?: string;
  }
>(({ label, role = 'region', className = '', ...rest }, ref) => {
  const named = label === undefined ? {} : { role, 'aria-label': label, tabIndex: 0 };
  return (
    <div
      ref={ref}
      {...named}
      {...rest}
      className={`min-h-0 ${SCROLL_AREA} ${label === undefined ? '' : SCROLL_FOCUS} ${className}`}
    />
  );
});
ScrollArea.displayName = 'ScrollArea';
