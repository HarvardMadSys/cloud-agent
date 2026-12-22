import type { ReactNode } from 'react';

import { PAGE_HEAD, SECTION_HEADING } from '../console';
import { InventoryActions } from './InventoryActions';

/**
 * The first row of the server inventory: the page's heading, or the
 * inventory's own when it stands alone, with Setup, Activity and Add server at
 * the far end.
 */
export default function ServersHead({
  header,
  active,
  blocked,
  onActivity,
  onAdd,
}: {
  header?: ReactNode;
  /** Operations still running or waiting on the administrator. */
  active: number;
  /** Why no server can be added now, as `addServerBlocked` answers. */
  blocked: string | null | undefined;
  onActivity: () => void;
  onAdd: () => void;
}) {
  return (
    <div className={PAGE_HEAD}>
      {header ?? <h2 className={SECTION_HEADING}>Server inventory</h2>}
      <InventoryActions active={active} blocked={blocked} onActivity={onActivity} onAdd={onAdd} />
    </div>
  );
}
