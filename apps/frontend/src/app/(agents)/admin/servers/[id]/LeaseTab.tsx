import Link from 'next/link';
import { useState } from 'react';

import { Button } from '@/components/ui/Button';
import {
  rotateComputeAllocation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';

import { LIST_LINK, WARNING_TEXT } from '../../console';
import { leaseOutlook, tokenNeededAt } from '../../hosts/lease';
import { useComputeIntent } from '../../hosts/useComputeIntent';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { ExtendLease } from './ExtendLease';
import type { LostRequest } from './extension';
import { LeaseFacts } from './LeaseFacts';
import { LeaseSettings } from './LeaseSettings';
import { ReplaceServer } from './ReplaceServer';
import { isAutoscaled } from './serverSettings';

/** Why nothing can be asked of the provider now, in the control plane's words. */
const HINDRANCES = new Set([
  'provider_unavailable',
  'credential_rejected',
  'credential_address_changed',
  'observation_stale',
]);

/** Why the lease cannot be changed or extended now. Empty where it can be. */
function hindrances(allocation: ComputeAllocation): string[] {
  const { allowed_actions, blocked_reasons, desired_state } = allocation;
  const allows = (action: (typeof allowed_actions)[number]) => allowed_actions.includes(action);
  if (allows('policy') && allows('extend')) return [];
  const reasons = blocked_reasons
    .filter(({ code }) => HINDRANCES.has(code))
    .map(({ message }) => message);
  if (allows('policy') || reasons.length) return reasons;
  if (isAutoscaled(allocation)) return [];
  if (desired_state === 'absent') return ['This server is being released.'];
  return ['This lease cannot be changed from here.'];
}

/** The way to an account that needs its token. The facts have it for a lease that is renewed. */
function AccountLink({ allocation }: { allocation: ComputeAllocation }) {
  const account = tokenNeededAt(allocation);
  if (!account || leaseOutlook(allocation, null, Date.now()) === 'accountNeedsToken') return null;
  return (
    <p className="text-sm leading-6">
      <Link href={account} className={LIST_LINK}>
        Open the account
      </Link>
    </p>
  );
}

export function LeaseTab({
  shown,
  allocation,
  address,
  inventory,
  onOperation,
  onShowOperation,
}: {
  shown: boolean;
  allocation: ComputeAllocation;
  /** This tab's own address, to copy with the name of a setting. */
  address: string;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}) {
  const [open, setOpen] = useState<'extend' | 'replace' | null>(null);
  const [lost, setLost] = useState<{ server: string; request: LostRequest | null }>();
  // Kept while the dialog is closed, so that a request whose answer was lost is not made twice.
  const { intend, forgetIntent } = useComputeIntent((operation) => {
    setOpen(null);
    onOperation(operation);
  });
  const { id, revision, allowed_actions } = allocation;
  const extendable = allowed_actions.includes('extend');
  const replaceable = allowed_actions.includes('rotate');

  async function replace() {
    await intend('rotate', (requestId) =>
      rotateComputeAllocation(id, { request_id: requestId, expected_revision: revision }),
    );
    forgetIntent('rotate');
  }

  return (
    <>
      <LeaseFacts allocation={allocation} inventory={inventory} onShowOperation={onShowOperation} />
      {hindrances(allocation).map((why) => (
        <p key={why} className={WARNING_TEXT}>
          {why}
        </p>
      ))}
      <AccountLink allocation={allocation} />
      {(extendable || replaceable) && (
        <div className="flex flex-wrap gap-2">
          {extendable && <Button onClick={() => setOpen('extend')}>Extend now</Button>}
          {replaceable && <Button onClick={() => setOpen('replace')}>Replace server</Button>}
        </div>
      )}
      <div className="flex max-w-[46rem] flex-col gap-9">
        <LeaseSettings shown={shown} allocation={allocation} address={address} />
      </div>
      {open === 'extend' && (
        <ExtendLease
          allocation={allocation}
          inventory={inventory}
          lost={lost?.server === id ? lost.request : null}
          onLost={(request) => setLost({ server: id, request })}
          onClose={() => setOpen(null)}
        />
      )}
      {open === 'replace' && (
        <ReplaceServer allocation={allocation} onReplace={replace} onClose={() => setOpen(null)} />
      )}
    </>
  );
}
