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
 * `set` starts again with a screenful.
 */
export function useRowSteps(total: number, set = 0): number {
  const [drawn, setDrawn] = useState(FIRST_ROWS);
  const [started, setStarted] = useState(set);
  if (started !== set) {
    setStarted(set);
    setDrawn(FIRST_ROWS);
  }
  useEffect(() => {
    if (drawn >= total) return;
    const frame = requestAnimationFrame(() =>
      setDrawn((current) => Math.min(current + NEXT_ROWS, total)),
    );
    return () => cancelAnimationFrame(frame);
  }, [drawn, total]);
  return Math.min(drawn, total);
}

/**
 * The first cell of a row not drawn yet: a line of text and a smaller one, and `third` for another.
 * One cell, because a span over columns the table hides would add them back.
 */
export function RowRoom({ third }: { third?: string }) {
  return (
    <td className={DATA_TD}>
      <span className="block">&nbsp;</span>
      <span className="block text-xs">&nbsp;</span>
      {third && <span className={`block ${third}`}>&nbsp;</span>}
    </td>
  );
}
