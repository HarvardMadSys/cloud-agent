'use client';

// One category stands out in the bar, the trend and the rows at once while the pointer is on any of
// them. It is a data attribute on the element that holds them, so that a moving pointer draws no
// component again.

import { useMemo, type RefObject } from 'react';
import { PALETTE } from '@/design/colors/context';

function partAt(target: EventTarget | null): string | null {
  // The chart answers the pointer by column, and only shows what is pointed at elsewhere.
  if (!(target instanceof Element) || target.closest('[data-scrub]')) return null;
  const mark = target.closest('[data-part], [data-part-row]');
  const key = mark?.getAttribute('data-part') ?? mark?.getAttribute('data-part-row');
  return key && key in PALETTE ? key : null;
}

/** For the element that holds the marks (`data-part`) and their rows (`data-part-row`). */
export function useCrossHighlight(root: RefObject<HTMLElement>) {
  return useMemo(() => {
    const light = (key: string | null) => {
      if (key) root.current?.setAttribute('data-lit', key);
      else root.current?.removeAttribute('data-lit');
    };
    return {
      className: 'agent-context-parts',
      onPointerOver: (event: { target: EventTarget }) => light(partAt(event.target)),
      onPointerLeave: () => light(null),
    };
  }, [root]);
}
