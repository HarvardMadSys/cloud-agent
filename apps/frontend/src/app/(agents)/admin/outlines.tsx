'use client';

// What an admin page draws where something is still being read: its outline, in the geometry of
// what comes, so nothing on the page moves when it arrives. `useSkeleton` says when it is drawn;
// until then it holds the place unseen.

import type { ReactNode } from 'react';

import { useDrawn } from '@/components/ui/BelowRead';
import { Bone } from '@/components/ui/Bone';
import { DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';

export { Outlined } from '@/components/ui/Outlined';

/** `BelowRead` for a block that holds its room while it is unseen, so that the page can scroll. */
export function Below({
  ready,
  className = '',
  children,
}: {
  ready: boolean;
  className?: string;
  children: ReactNode;
}) {
  const drawn = useDrawn(ready);
  return <div className={`${className} ${drawn ? '' : 'invisible'}`}>{children}</div>;
}

export interface OutlineColumn {
  label?: ReactNode;
  /** The width of what its cells hold, as a class. */
  bone: string;
  /** Lines in a cell; one unless given. */
  lines?: number;
  /** Right-aligned, as a column of numbers is. */
  end?: boolean;
}

/**
 * The outline of a table drawn with `DATA_TABLE`: its own headings over a few rows as tall as
 * `row` says. A short table is the common case, so `rows` stays small unless the count is known.
 */
export function TableOutline({
  columns,
  rows,
  row,
  className = '',
}: {
  columns: OutlineColumn[];
  rows: number;
  /** The height of a row, as a class. */
  row: string;
  /** The table's minimum width, as a class. */
  className?: string;
}) {
  return (
    <table className={`${DATA_TABLE} ${className}`}>
      <thead>
        <tr>
          {columns.map(({ label, end }, index) => (
            <th key={index} className={`${DATA_TH} ${end ? 'text-right' : ''}`}>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {Array.from({ length: rows }, (_, index) => (
          <tr key={index} className={`${row} [&:last-child>*]:border-b-0`}>
            {columns.map(({ bone, lines = 1, end }, column) => (
              <td key={column} className={`${DATA_TD} !py-0`}>
                {Array.from({ length: lines }, (_line, line) => (
                  <Bone
                    key={line}
                    className={`my-1.5 h-2.5 ${bone} ${end ? 'ml-auto' : ''} ${line > 0 ? 'opacity-60' : ''}`}
                  />
                ))}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The outline of a list of facts or settings: a label and a value to a row. */
export function RowsOutline({ rows, row = 'h-10' }: { rows: number; row?: string }) {
  return (
    <div>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className={`flex items-center justify-between gap-6 border-b border-border/60 last:border-b-0 ${row}`}
        >
          <Bone className="h-2.5 w-2/5" />
          <Bone className="h-2.5 w-1/5" />
        </div>
      ))}
    </div>
  );
}

/** The outline of a headed block of such rows. */
export function GroupOutline({ rows, row }: { rows: number; row?: string }) {
  return (
    <div className="min-w-0">
      <div className="border-b border-border pb-2">
        <Bone className="my-1.5 h-3 w-32" />
      </div>
      <div className="pt-3">
        <RowsOutline rows={rows} row={row} />
      </div>
    </div>
  );
}
