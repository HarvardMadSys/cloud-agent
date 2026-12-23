import { useLayoutEffect, useRef, type KeyboardEvent, type RefObject } from 'react';

import styles from './TableScrollbar.module.css';

/**
 * `TableScroll`'s scrollbar over a long table, in view however far down the page is: it drags to
 * any column, its thumb says how far along the table is, and the keyboard moves it.
 */
export function TableScrollbar({
  label,
  controls,
  scroller,
  track,
  at,
  max,
}: {
  label: string;
  /** The id of the box it scrolls, and the box. */
  controls: string;
  scroller: RefObject<HTMLElement>;
  /** The scrollbar itself. */
  track: RefObject<HTMLDivElement>;
  /** The box's own `scrollLeft`, and how far it can scroll. */
  at: number;
  max: number;
}) {
  // The table can scroll by other means, and the track's own width follows a resize. It takes the
  // box's place now, not `at`, which a drag may have left behind.
  const placed = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (!track.current || !scroller.current) return;
    track.current.scrollLeft = scroller.current.scrollLeft;
    placed.current = track.current.scrollLeft;
  }, [scroller, track, at, max]);
  const scrollTo = (left: number) => {
    if (scroller.current) scroller.current.scrollLeft = left;
  };
  const onScroll = () => {
    const left = track.current?.scrollLeft ?? 0;
    // Its own placing above comes back as a scroll, by when a key may have moved the table on.
    if (left === placed.current) return;
    placed.current = null;
    scrollTo(left);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const element = scroller.current;
    if (!element || event.altKey || event.ctrlKey || event.metaKey) return;
    // Pages and ends follow the writing direction; the arrows point where they go.
    const onward = getComputedStyle(element).direction === 'rtl' ? -1 : 1;
    const left = element.scrollLeft;
    const page = onward * element.clientWidth * 0.75;
    const destinations: Record<string, number> = {
      ArrowLeft: left - 48,
      ArrowRight: left + 48,
      PageUp: left - page,
      PageDown: left + page,
      Home: 0,
      End: onward * max,
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    scrollTo(destinations[event.key]);
  };
  return (
    // Over the table's pinned column.
    <div className="sticky top-0 z-20 bg-surface py-1.5">
      <div
        ref={track}
        role="scrollbar"
        aria-label={label}
        aria-controls={controls}
        aria-orientation="horizontal"
        aria-valuemin={0}
        aria-valuemax={Math.round(max)}
        aria-valuenow={Math.round(Math.abs(at))}
        tabIndex={0}
        className={`ui-focus-ring ${styles.scrollbar}`}
        onScroll={onScroll}
        onKeyDown={onKeyDown}
      >
        <div aria-hidden="true" className="h-px" style={{ width: `calc(100% + ${max}px)` }} />
      </div>
    </div>
  );
}
