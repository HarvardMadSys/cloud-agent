'use client';

import { useCallback, useLayoutEffect, useRef } from 'react';
import { isAtEnd, scrollEndOf, scrollToOffset } from './scroll';

/**
 * Keeps the newest row of a growing list in view while its reader is at the end, and leaves a
 * reader who scrolled up where they are. `find` gives the element that scrolls and must keep its
 * identity. Call what this returns in a layout effect on what makes the list grow, so that a
 * followed row never shows below the edge first.
 *
 * Chat and the Trajectory, which also hold a place in the middle of the page as it changes, have
 * hooks of their own on the same parts (`lib/scroll.ts`).
 */
export function useFollowEnd(
  find: () => HTMLElement | null,
  {
    opensAtEnd,
    opened = '',
  }: {
    /** Whether it opens at its end. Otherwise it follows only once the reader gets there. */
    opensAtEnd: boolean;
    /** Names the list, where one element shows several in turn: each opens anew. */
    opened?: string;
  },
): () => void {
  const following = useRef(opensAtEnd);
  useLayoutEffect(() => {
    const element = find();
    if (!element) return undefined;
    const onScroll = () => {
      following.current = isAtEnd(scrollEndOf(element));
    };
    if (opensAtEnd) following.current = true;
    else onScroll();
    element.addEventListener('scroll', onScroll, { passive: true });
    return () => element.removeEventListener('scroll', onScroll);
  }, [find, opensAtEnd, opened]);
  return useCallback(() => {
    const element = find();
    if (element && following.current) scrollToOffset(element, scrollEndOf(element).max);
  }, [find]);
}
