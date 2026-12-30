import { clockTime } from '@/components/features/admin/dates';
import { RetryNotice } from '@/components/ui/RetryNotice';

import { Time } from '../shared';
import type { ServerInventory } from './useServerInventory';

/** Why the servers could not be read again, with when what the page shows was read. */
export default function InventoryUnread({
  inventory: { error, readAt, refresh },
}: {
  inventory: ServerInventory;
}) {
  if (!error) return null;
  return (
    <RetryNotice
      className="text-sm"
      message={error}
      detail={
        <>
          Last updated{' '}
          <Time value={readAt} fallback="Not observed">
            {clockTime(readAt)}
          </Time>
          .
        </>
      }
      label="Refresh resource state"
      onRetry={() => void refresh()}
    />
  );
}
