import type { ReactNode } from 'react';

import { SECTION_HEADING } from '@/components/ui/Section';

import { InventoryActions } from './InventoryActions';

/**
 * The first row of the server inventory: the page's heading, or the
 * inventory's own when it stands alone, with its actions at the far end.
 */
export default function ServersHead({
  header,
  active,
  onActivity,
}: {
  header?: (actions: ReactNode) => ReactNode;
  /** Operations still running or waiting on the administrator. */
  active: number;
  onActivity: () => void;
}) {
  const actions = <InventoryActions active={active} onActivity={onActivity} />;
  if (header) return <div>{header(actions)}</div>;
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <h2 className={SECTION_HEADING}>Server inventory</h2>
      {actions}
    </div>
  );
}
