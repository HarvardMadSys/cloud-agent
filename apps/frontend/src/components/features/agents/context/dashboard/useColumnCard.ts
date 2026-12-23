'use client';

// Which column of the trend has its numbers beside it: the one under a mouse, or the selected one
// once the arrow keys or a finger chose it, since neither rests on the chart.

import { useEffect, useRef, useState, type PointerEvent, type RefObject } from 'react';

export function useColumnCard(
  chart: RefObject<HTMLElement>,
  columns: number,
  selected: number | null,
) {
  const [hover, setHover] = useState<number | null>(null);
  const [held, setHeld] = useState(false);
  const mouse = useRef(true);
  // Escape and a press elsewhere put the selected column's card away.
  useEffect(() => {
    if (!held) return;
    const press = (event: Event) => {
      if (!chart.current?.contains(event.target as Node)) setHeld(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setHeld(false);
    };
    document.addEventListener('pointerdown', press);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', press);
      document.removeEventListener('keydown', escape);
    };
  }, [chart, held]);
  // A range that has moved under the pointer may be shorter than the last one.
  const hovered = hover !== null && hover < columns ? hover : null;
  return {
    hovered,
    carded: hovered ?? (held ? selected : null),
    onHover: setHover,
    onPointerDown: (event: PointerEvent) => {
      mouse.current = event.pointerType === 'mouse';
    },
    /** What chose the selected column; null when the reader has left the chart. */
    hold: (by: 'keys' | 'press' | null) => {
      if (by === 'keys') setHover(null);
      setHeld(by === 'keys' || (by === 'press' && !mouse.current));
    },
  };
}
