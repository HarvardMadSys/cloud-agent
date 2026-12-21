'use client';

import { useCallback, useEffect, useState } from 'react';

/**
 * The height of the step list's sticky header, kept current as its controls
 * wrap and the overview changes size. A row the keys or a link bring into view
 * leaves this much room above it, so it lands below the header, not under it.
 * Null until measured, and where the browser cannot observe sizes.
 */
export function useStickyHeight(): [(node: HTMLElement | null) => void, number | null] {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [height, setHeight] = useState<number | null>(null);
  const ref = useCallback((element: HTMLElement | null) => setNode(element), []);
  useEffect(() => {
    if (!node || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => setHeight(node.offsetHeight);
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    measure();
    return () => observer.disconnect();
  }, [node]);
  return [ref, height];
}
