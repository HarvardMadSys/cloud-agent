'use client';

import { useEffect, useState } from 'react';

/**
 * The height of the step list's sticky header, so a row brought into view lands below it. Null
 * until measured.
 */
export function useStickyHeight(): [(node: HTMLElement | null) => void, number | null] {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [height, setHeight] = useState<number | null>(null);
  useEffect(() => {
    if (!node || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => setHeight(node.offsetHeight);
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    measure();
    return () => observer.disconnect();
  }, [node]);
  return [setNode, height];
}
