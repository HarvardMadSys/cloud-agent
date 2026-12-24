'use client';

// Each request drawn as the stored items it carried, one band per item. Adapted from bowenliang123/
// dsh-context `trendDnaBars.tsx` (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001).

import { memo } from 'react';
import { partOf, swatchOf } from './palette';
import { dnaDelta, type DnaItems, type TrendColumn } from './trendModel';

function DnaColumnsView({
  visible,
  bands,
  delta,
  x,
  y,
  width,
}: {
  visible: TrendColumn[];
  bands: ReadonlyMap<number, DnaItems>;
  delta: boolean;
  x: (i: number) => number;
  y: (value: number) => number;
  width: number;
}) {
  return (
    <>
      {visible.map(({ index }, i) => {
        const items = bands.get(index);
        if (!items) return null;
        const previous = i > 0 ? (bands.get(visible[i - 1].index) ?? null) : null;
        const stacks = dnaStacks(items, delta ? previous : null, delta);
        return stacks.map(({ items: stack, dir }) => {
          let acc = 0;
          return stack.map(([key, category, tokens]) => {
            const from = acc;
            acc += tokens * dir;
            const top = Math.min(y(from), y(acc));
            const height = Math.max(0.5, Math.abs(y(from) - y(acc)));
            return (
              <rect
                key={`${index}-${dir}-${key}`}
                x={x(i) - width / 2}
                y={top}
                width={width}
                height={height}
                className={`${swatchOf(category).fill} stroke-surface`}
                // An edge round a band this thin would cover its colour.
                strokeWidth={height > 3 ? 0.5 : 0}
                data-part={partOf(category)}
              />
            );
          });
        });
      })}
    </>
  );
}

/** Thousands of bands, so the pointer over them must draw none again. */
export const DnaColumns = memo(DnaColumnsView);

function dnaStacks(
  items: DnaItems,
  previous: DnaItems | null,
  delta: boolean,
): { items: DnaItems; dir: 1 | -1 }[] {
  if (!delta) return [{ items, dir: 1 }];
  const change = dnaDelta(items, previous);
  return [
    { items: change.up, dir: 1 },
    { items: change.down, dir: -1 },
  ];
}
