import { Drawer } from '@/components/ui/Drawer';
import type { ComputeConnection } from '@/lib/api/compute';

import type { ConnectionUses } from '../../../reads/connections';
import { UsedBy } from '../RemoveConnection';

/** One account: what uses it, with the way to each server. */
export function AccountDrawer({
  account,
  provider,
  uses,
  onClose,
}: {
  account: ComputeConnection;
  /** Its provider's name. */
  provider: string;
  uses?: ConnectionUses;
  onClose: () => void;
}) {
  return (
    <Drawer title={account.name} description={`${provider} account`} onClose={onClose} lang="en">
      <UsedBy uses={uses} />
    </Drawer>
  );
}
