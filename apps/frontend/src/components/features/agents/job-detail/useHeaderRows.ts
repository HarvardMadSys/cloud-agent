'use client';

import { useContext, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { SidebarMotionSignal, type ListMotion } from '../sidebar/sidebarMotionSignal';

/**
 * The narrowest header, in rem of its content box, whose one row holds every control that can show
 * at once and a title of 12rem, measured in English, which needs the most
 * (`steady-header.spec.ts`).
 */
export const ONE_ROW_FITS_REM = 72;
/**
 * A little more than one row needs, so a header that only just fits does not flip as it is
 * resized.
 */
export const ONE_ROW_FROM_REM = 74;
/**
 * The least a cut title keeps. A wider font than the widths above were measured in leaves it less,
 * and the header then takes two rows.
 */
export const TITLE_LEAST_REM = 10;

interface HeaderMeasure {
  oneRow: boolean;
  width: number;
  rem: number;
  /**
   * While the task list moves, how much wider the header will be once it stops, or null where that
   * is not known. Undefined while the list is still.
   */
  growth?: number | null;
  /** The title's width in one row where it is cut short; undefined where it shows whole. */
  cutTitle?: number;
  /** The width the title was last found to need for its 10rem; 0 where it never ran short. */
  needs: number;
}

/**
 * Whether the header has one row. While the task list moves, the header is judged at the width it
 * will have once the list stops, and takes one row only once a closing list has gone, so the row
 * is never squeezed beside a moving list.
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

function contentWidth(header: HTMLElement): number {
  const style = getComputedStyle(header);
  return (
    header.clientWidth -
    (parseFloat(style.paddingLeft) || 0) -
    (parseFloat(style.paddingRight) || 0)
  );
}

/** Undefined where the title shows whole. */
function cutWidth(title: HTMLElement | null): number | undefined {
  if (!title || title.scrollWidth <= title.clientWidth) return undefined;
  return title.getBoundingClientRect().width;
}

const rootRem = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;

/**
 * The header's rows, and the elements they are measured on. Only `probeRef`, as wide as the header
 * and 1rem tall, is observed: a header that observed itself made the browser report a
 * ResizeObserver loop at every change of rows.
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
    // `sync` draws the change in the frame that prompted it: the observer and the fonts' event run
    // before that frame is painted.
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

  // A title cut too short in the rows just drawn sends them back to two.
  useLayoutEffect(() => {
    drawn.current = { oneRow, motion };
    decide.current(false);
  }, [oneRow, motion]);

  return { oneRow, headerRef, titleRef, probeRef };
}
