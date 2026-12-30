'use client';

import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { translationOf } from '@/lib/geometry';
import { motionAllowed } from '@/lib/motion';
import { playSlide } from '@/lib/slide';

// Where the window has no room for the task list beside the page (`compact:`), the list lies under
// the page, which slides aside to uncover it and leaves a strip of itself. The page keeps its place
// and what it shows, and cannot be reached meanwhile.

/** The list: all of the window but a finger's strip, and no wider than it needs. */
const UNDER =
  'absolute inset-y-0 left-0 w-[min(calc(100%-3.5rem),22.5rem)] bg-surface-muted pl-safe-l pt-safe-t [&>[role=separator]]:hidden [&>aside]:!w-full';
/** The page beside it, moved by its place: a transform would hold the fixed layers in it. */
const ASIDE = 'left-[min(calc(100%-3.5rem),22.5rem)]';
/** The page, with a shade that comes over it while it is aside. */
const PAGE =
  'relative z-[1] bg-surface after:pointer-events-none after:absolute after:inset-0 after:z-50 after:bg-black/15 after:opacity-0 after:transition-opacity after:duration-enter dark:after:bg-black/40';

/** The classes of the list and the page. `under` is false where they stand side by side. */
export function asideClasses(under: boolean, open: boolean, uncovered: boolean) {
  if (!under) return { list: '', page: '', strip: '' };
  return {
    list: uncovered ? UNDER : '',
    page: `${PAGE} ${uncovered ? 'shadow-xl' : ''} ${open ? `${ASIDE} after:opacity-100` : ''}`,
    strip: `absolute inset-y-0 right-0 z-[2] cursor-default ${ASIDE}`,
  };
}

interface PageAside {
  page: RefObject<HTMLDivElement>;
  /** The list is seen, also while the page slides back over it. */
  uncovered: boolean;
}

/** Slides the page as `open` changes, while `list` is the element `under` it. */
export function usePageAside(
  under: boolean,
  open: boolean,
  list: RefObject<HTMLElement>,
): PageAside {
  const page = useRef<HTMLDivElement>(null);
  const placed = useRef(open);
  const slide = useRef<Animation | null>(null);
  const [drawn, setDrawn] = useState(open);

  useLayoutEffect(() => {
    if (under && placed.current === open) return;
    placed.current = open;
    const element = page.current;
    if (!under || !element || !motionAllowed(element)) {
      slide.current?.cancel();
      slide.current = null;
      setDrawn(open);
      return;
    }
    const width = list.current?.offsetWidth ?? 0;
    // Where the last slide has it, when the reader turns back midway.
    const moved = translationOf(element).x;
    slide.current?.cancel();
    const sliding = playSlide(element, { x: moved + (open ? -width : width) });
    slide.current = sliding;
    setDrawn(true);
    sliding.onfinish = () => {
      slide.current = null;
      setDrawn(open);
    };
  }, [under, open, list]);
  useLayoutEffect(() => () => slide.current?.cancel(), []);

  return { page, uncovered: open || drawn };
}
