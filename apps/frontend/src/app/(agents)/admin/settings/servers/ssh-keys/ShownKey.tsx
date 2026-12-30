'use client';

import { Bone } from '@/components/ui/Bone';
import type { ComputeConnection } from '@/lib/api/compute';

import { useAdminView } from '../../../adminKept';
import { ReadNotice } from '../../../ReadNotice';
import { savedConnections } from '../../../reads/connections';
import { useAdminRead } from '../../../useAdminRead';
import { UsedBy } from '../RemoveConnection';
import { KeyDrawer } from './KeyDrawer';

/** A key's drawer away from the list of the keys, which has read already what uses each. */
export function ShownKey({
  sshKey,
  onDenied,
  onClose,
}: {
  sshKey: ComputeConnection;
  onDenied: (cause: unknown) => void;
  onClose: () => void;
}) {
  const { data, error, stale, retry } = useAdminRead(useAdminView(savedConnections), 0, onDenied);
  const usedBy = data ? (
    <UsedBy uses={data.uses[sshKey.id]} />
  ) : (
    <UsedBy>{error ? null : <Bone className="h-2.5 w-24" />}</UsedBy>
  );
  return (
    <KeyDrawer
      sshKey={sshKey}
      usedBy={
        <>
          {usedBy}
          <ReadNotice error={error} stale={stale} onRetry={retry} />
        </>
      }
      onClose={onClose}
    />
  );
}
