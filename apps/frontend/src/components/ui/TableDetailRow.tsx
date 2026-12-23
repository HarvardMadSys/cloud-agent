'use client';

import type { ReactNode } from 'react';
import { useOpenedAfterMount } from '@/lib/useOpenedAfterMount';

/**
 * What a row of a table opens under it: one cell across the table. It is drawn whether open or
 * not, so that it fades in when the reader opens it and is simply there where the page opened it.
 *
 * Opacity only, and on the cell: a table row does not take a transform everywhere, and what is
 * inside may be pinned to the table's box or place menus on the window.
 */
export function TableDetailRow({
  open,
  columns,
  id,
  className,
  children,
}: {
  open: boolean;
  /** How many columns the table has. */
  columns: number;
  /** For the `aria-controls` of what opens it. */
  id?: string;
  /** The cell's. As in `DATA_ROW`, its hairline goes at the table's end. */
  className: string;
  /** Asked only while it is open. */
  children: () => ReactNode;
}) {
  const opened = useOpenedAfterMount(open);
  if (!open) return null;
  return (
    <tr id={id} className="[tbody:last-child>&:last-child>*]:border-b-0">
      <td colSpan={columns} className={`${className} ${opened ? 'ui-enter' : ''}`}>
        {children()}
      </td>
    </tr>
  );
}
