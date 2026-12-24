'use client';

import { useEffect, useState, type RefObject } from 'react';
import { scrollerOf } from '@/lib/geometry';

/** How far beyond the visible part a place counts as near. */
const AHEAD = '600px 0px';

/**
 * Whether the node's place has come near the visible part of what it scrolls in; once near, it
 * stays so.
 */
export function useNearView(ref: RefObject<HTMLElement>): boolean {
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    const node = ref.current;
    if (near || !node) return undefined;
    // A document's table lies in a box of its own, which scrolls sideways and is as tall as it.
    const outside = node.closest('table')?.parentElement ?? node;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true);
      },
      { root: scrollerOf(outside), rootMargin: AHEAD },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [near, ref]);
  return near;
}
