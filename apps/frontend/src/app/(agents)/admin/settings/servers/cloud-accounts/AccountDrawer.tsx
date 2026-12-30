import { Drawer } from '@/components/ui/Drawer';
import type { ComputeConnection } from '@/lib/api/compute';

import { ConnectionAdded } from '../../../hosts/ConnectionAdded';
import type { ConnectionUses } from '../../../reads/connections';
import { UsedBy } from '../RemoveConnection';

/** One account: what uses it, with the way to each server, and who added it. */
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
      <div className="space-y-5">
        <UsedBy uses={uses} />
        <ConnectionAdded connection={account} />
      </div>
    </Drawer>
  );
}
