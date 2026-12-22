'use client';

import { useContext, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { SidebarMotionSignal, type ListMotion } from '../sidebar/sidebarMotionSignal';

// Whether the task header puts its title beside its controls on one row. The
// header's own width decides. A rule on the window's width had to leave room
// for the task list at its widest (520px) beside every control, and that
// needed a window of about 1800px, so most screens never had the row.

/**
 * The narrowest header, in rem of its content box, whose one row holds every
 * control that can show at once and a title of 12rem: the view tabs, Chat's
 * activity control, the to-dos and subagent toggles, Changes' and Stop's
 * places, the workspace toggle, the status pill at its fixed width, a fork's
 * badges and the task menu. English needs the most, 934px besides the title in
 * Inter, the app's font, and as much where the system has only DejaVu Sans,
 * which leaves a title of 13.6rem here (`steady-header.spec.ts` holds the title
 * to 10rem).
 */
export const ONE_ROW_FITS_REM = 72;
/**
 * A header in two rows takes one from this width, a little more than it needs,
 * so a header that only just fits does not flip as the window or the task
 * list is resized.
 */
export const ONE_ROW_FROM_REM = 74;
/**
 * The least a title cut short beside the controls keeps, in rem. A font wider
 * than the ones the widths above were measured in leaves the title less, and
 * the header then takes two rows whatever its width.
 */
export const TITLE_LEAST_REM = 10;

export interface HeaderMeasure {
  /** Whether the header has one row now. */
  oneRow: boolean;
  /** Its width inside its padding, in px. */
  width: number;
  /** The root font size, in px. */
  rem: number;
  /**
   * While the task list moves, how much wider the header will be once it
   * stops, in px, or null where that is not known. Undefined while the list
   * is still.
   */
  growth?: number | null;
  /** The title's width in one row where it is cut short; undefined where it shows whole. */
  cutTitle?: number;
  /** The width the title was last found to need for its 10rem; 0 where it never ran short. */
  needs: number;
}

/**
 * Whether the header has one row. While the task list moves, the header is
 * judged at the width it will have once the list stops. So it takes two rows
 * as soon as an opening list would leave the row too little room, and takes
 * one row only once a closing list has gone: the row is never squeezed beside
 * a moving list. Where the end of a motion is not known, the header keeps its
 * rows until the list stops.
 */
export function headerRows({
  oneRow,
  width,
  rem,
  growth,
  cutTitle,
  needs,
}: HeaderMeasure): boolean {
  if (oneRow && cutTitle !== undefined && cutTitle < TITLE_LEAST_REM * rem) return false;
  if (growth === null) return oneRow;
  const settled = width + (growth ?? 0);
  if (oneRow) return settled >= ONE_ROW_FITS_REM * rem;
  return growth === undefined && settled >= Math.max(ONE_ROW_FROM_REM * rem, needs);
}

/** The header's width inside its padding, which decides its rows. */
function contentWidth(header: HTMLElement): number {
  const style = getComputedStyle(header);
  return (
    header.clientWidth -
    (parseFloat(style.paddingLeft) || 0) -
    (parseFloat(style.paddingRight) || 0)
  );
}

/** The title's width where it is cut short to fit, or undefined where it shows whole. */
function cutWidth(title: HTMLElement | null): number | undefined {
  if (!title || title.scrollWidth <= title.clientWidth) return undefined;
  return title.getBoundingClientRect().width;
}

const rootRem = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;

/**
 * The header's rows (`headerRows`), and the elements they are measured on:
 * the header, its title, and a probe as wide as the header and 1rem tall.
 * Only the probe is observed. It resizes when the header's width or the root
 * font size changes, and not when the header changes its rows, so the
 * observer never resizes what it observes; a header that observed itself made
 * the browser report a ResizeObserver loop at every change of rows. Fonts
 * that finish loading, and the task list starting and stopping, are judged
 * too.
 */
export function useHeaderRows() {
  const headerRef = useRef<HTMLElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const probeRef = useRef<HTMLSpanElement>(null);
  const [oneRow, setOneRow] = useState(false);
  const motion = useContext(SidebarMotionSignal);
  // The rows and the list's motion as last drawn, for callbacks outside React.
  const drawn = useRef<{ oneRow: boolean; motion: ListMotion }>({ oneRow, motion });
  const decide = useRef<(sync: boolean) => void>(() => undefined);

  useLayoutEffect(() => {
    const header = headerRef.current;
    const probe = probeRef.current;
    if (!header || !probe) return;
    let live = true;
    let rem = 0;
    let needs = 0;
    // `sync` draws the change in the frame that prompted it: the observer and
    // the fonts' event run before that frame is painted. A change made in a
    // layout effect is drawn before the paint without it.
    decide.current = (sync) => {
      if (!live) return;
      const { oneRow: current, motion: list } = drawn.current;
      const size = rootRem();
      // Another root font size changes every width the title was measured at.
      if (size !== rem) needs = 0;
      rem = size;
      const width = contentWidth(header);
      const cutTitle = current ? cutWidth(titleRef.current) : undefined;
      if (cutTitle !== undefined && cutTitle < TITLE_LEAST_REM * rem) {
        // Every pixel the header gains in one row goes to the title.
        needs = width + TITLE_LEAST_REM * rem - cutTitle;
      }
      const growth = list.moving ? list.pageGrowth() : undefined;
      const next = headerRows({ oneRow: current, width, rem, growth, cutTitle, needs });
      if (next === current) return;
      drawn.current = { ...drawn.current, oneRow: next };
      if (sync) flushSync(() => setOneRow(next));
      else setOneRow(next);
    };
    const observer =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => decide.current(true));
    observer?.observe(probe);
    // A font that loads late can be wider than the one the title was measured in.
    const fonts = typeof document.fonts === 'undefined' ? null : document.fonts;
    const loaded = () => {
      needs = 0;
      decide.current(true);
    };
    fonts?.addEventListener('loadingdone', loaded);
    return () => {
      live = false;
      observer?.disconnect();
      fonts?.removeEventListener('loadingdone', loaded);
    };
  }, []);

  // The rows just drawn, which a title cut too short sends back to two, and
  // the list's motion starting or stopping.
  useLayoutEffect(() => {
    drawn.current = { oneRow, motion };
    decide.current(false);
  }, [oneRow, motion]);

  return { oneRow, headerRef, titleRef, probeRef };
}
