import { Drawer } from '@/components/ui/Drawer';
import type { ComputeConnection } from '@/lib/api/compute';

import SshKeyFacts from '../../../hosts/SshKeyFacts';
import SshKeyName from '../../../hosts/SshKeyName';
import type { ConnectionUses } from '../../../reads/connections';
import { UsesList } from '../RemoveConnection';

/** One key: what a machine needs to accept it, the machines it may sign in to, and what uses it. */
export function KeyDrawer({
  sshKey,
  uses,
  onClose,
}: {
  sshKey: ComputeConnection;
  uses?: ConnectionUses;
  onClose: () => void;
}) {
  return (
    <Drawer title={sshKey.name} description="SSH key" onClose={onClose} lang="en">
      <div className="space-y-5">
        <SshKeyFacts connection={sshKey} />
        <section className="space-y-1">
          <h3 className="text-sm leading-6 text-secondary">Used by</h3>
          {uses ? <UsesList uses={uses} /> : <p className="text-sm text-muted">Nothing</p>}
        </section>
        <section className="space-y-1">
          <h3 className="text-sm leading-6 text-secondary">Fingerprint</h3>
          <SshKeyName sshKey={sshKey} named={false} />
        </section>
      </div>
    </Drawer>
  );
}
