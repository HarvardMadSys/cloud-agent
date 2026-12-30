import type { ReactNode } from 'react';

import { Drawer } from '@/components/ui/Drawer';
import type { ComputeConnection } from '@/lib/api/compute';

import SshKeyFacts from '../../../hosts/SshKeyFacts';
import SshKeyName from '../../../hosts/SshKeyName';

/** One key: what a machine needs to accept it, the machines it may sign in to, and what uses it. */
export function KeyDrawer({
  sshKey,
  usedBy,
  onClose,
}: {
  sshKey: ComputeConnection;
  usedBy: ReactNode;
  onClose: () => void;
}) {
  return (
    <Drawer title={sshKey.name} description="SSH key" onClose={onClose} lang="en">
      <div className="space-y-5">
        <SshKeyFacts connection={sshKey} />
        {usedBy}
        <section className="space-y-1">
          <h3 className="text-sm leading-6 text-secondary">Fingerprint</h3>
          <SshKeyName sshKey={sshKey} named={false} />
        </section>
      </div>
    </Drawer>
  );
}
