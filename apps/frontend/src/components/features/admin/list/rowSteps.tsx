'use client';

import { useEffect, useState } from 'react';

import { DATA_TD } from '@/components/ui/dataTable';

/** About as many rows as a tall screen shows. */
const FIRST_ROWS = 20;
const NEXT_ROWS = 10;

/**
 * How many of a list's rows to draw so far: a screenful with the answer, then a few more in each
 * frame, so that a long page does not hold one frame for its whole layout. Each row after them is
 * already in the table, with `RowRoom` in place of its cells, so the table has its full height and
 * number of rows from the start. The caller memoizes its row, so that a step draws only the rows it
 * adds, and keeps the `<tr>` itself: a `<tr>` put in or taken out restyles the whole table. Another
 * `set` starts again with a screenful. Those up to `to`, the row to return to, are drawn at once.
 */
export function useRowSteps(total: number, set = 0, to = -1): number {
  const [drawn, setDrawn] = useState(FIRST_ROWS);
  const [started, setStarted] = useState(set);
  if (started !== set) {
    setStarted(set);
    setDrawn(FIRST_ROWS);
  }
  if (to >= drawn) setDrawn(to + NEXT_ROWS);
  useEffect(() => {
    if (drawn >= total) return;
    // It only adds: a frame of a shorter list may still run, and one that left `drawn` as it was
    // would be the last.
    const frame = requestAnimationFrame(() => setDrawn((current) => current + NEXT_ROWS));
    return () => cancelAnimationFrame(frame);
  }, [drawn, total, set]);
  return Math.min(drawn, total);
}

/**
 * The first cell of a row not drawn yet: a line of text and a `RowLine`. One cell, because a span
 * over columns the table hides would add them back.
 */
export function RowRoom() {
  return (
    <td className={DATA_TD}>
      <span className="block">&nbsp;</span>
      <span className="mt-0.5 block text-xs leading-4">&nbsp;</span>
    </td>
  );
}
