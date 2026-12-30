import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { Fact, Facts } from '@/components/ui/Facts';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeAllocation, ComputeOperation, ComputeRotation } from '@/lib/api/compute';
import { LiveText, useLiveClock } from '@/lib/liveClock';

import { DETAIL_LINK } from '../../console';
import { operationTone } from '../../hosts/compute-ui';
import { lastAsked, leaseOutlook, tokenNeededAt, type LeaseOutlook } from '../../hosts/lease';
import { operationState } from '../../hosts/operationWords';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { spanOf } from '../../overview/present';
import { Time } from '../../shared';

const RENEWAL: Record<LeaseOutlook, string> = {
  accountNeedsToken: 'Paused, its CloudLab account needs its token again',
  refused: 'Refused',
  accountRefused: 'Paused, the provider refuses the account',
  endUnknown: 'Paused, the provider has not confirmed the end',
  renews: 'Automatic',
  unclear: 'Unclear',
  ends: 'Not automatic',
  released: 'None, the server is being released',
};

const STOPPED = new Set<LeaseOutlook>([
  'accountNeedsToken',
  'refused',
  'accountRefused',
  'endUnknown',
]);

const MOVES: Record<string, string> = {
  pending: 'Queued',
  running: 'In progress',
  waiting: 'In progress',
  blocked: 'Needs attention',
  unknown: 'Needs attention',
  failed: 'Failed',
  succeeded: 'Completed',
  cancelled: 'Cancelled',
};

export const noEnd = ({ provider_id }: ComputeAllocation) =>
  provider_id === 'existing_ssh' ? 'Not managed' : 'Not reported';

function timeLeft(expiresAt: string): string {
  const left = Date.parse(expiresAt) - Date.now();
  return left > 0 ? spanOf(left) : 'None';
}

/** What is known of a server's lease: its end, what renews it, and the moves to another node. */
export function LeaseFacts({
  allocation,
  inventory: { operations, operationsRead },
  onShowOperation,
}: {
  allocation: ComputeAllocation;
  inventory: ServerInventory;
  onShowOperation: (id: string) => void;
}) {
  const { expires_at: end } = allocation;
  const read = operationsRead === 'read' ? operations : null;
  const outlook = useLiveClock(() => leaseOutlook(allocation, read, Date.now()));
  const asked = read && lastAsked(allocation, read);
  const unread = operationsRead === 'waiting' ? <Bone className="h-3 w-24" /> : 'Could not be read';
  return (
    <Facts label="Lease" look="columns">
      <Fact label="Ends" tone={end ? 'default' : 'muted'}>
        {end ? <Time value={end} /> : noEnd(allocation)}
      </Fact>
      {end && (
        <Fact label="Time left">
          <LiveText read={() => timeLeft(end)} />
        </Fact>
      )}
      <Fact label="Renewal" tone={outlook && STOPPED.has(outlook) ? 'warning' : 'default'}>
        {outlook ? RENEWAL[outlook] : unread}
        {outlook === 'accountNeedsToken' && (
          <>
            {' '}
            <Link href={tokenNeededAt(allocation)!} className={DETAIL_LINK}>
              Open the account
            </Link>
          </>
        )}
      </Fact>
      {(asked || read === null) && (
        <Fact label="Last asked">
          {asked ? <LastAsked operation={asked} onShow={onShowOperation} /> : unread}
        </Fact>
      )}
      <MoveFacts rotation={allocation.rotation} />
    </Facts>
  );
}

function MoveFacts({ rotation }: { rotation: ComputeRotation }) {
  const { last } = rotation;
  const decide = rotation.enabled && rotation.decide_at;
  const replace = rotation.enabled && rotation.replace_after;
  return (
    <>
      {decide && (
        <Fact label="Renewed or replaced from">
          <Time value={decide} />
        </Fact>
      )}
      {replace && (
        <Fact label="Replaced after">
          <Time value={replace} />
        </Fact>
      )}
      {last && (
        <Fact label="Last move">
          {[MOVES[last.state] ?? last.state, last.message].filter(Boolean).join(' · ')}
        </Fact>
      )}
    </>
  );
}

function LastAsked({
  operation,
  onShow,
}: {
  operation: ComputeOperation;
  onShow: (id: string) => void;
}) {
  return (
    <span className="flex flex-wrap items-baseline gap-x-3">
      <button type="button" className={DETAIL_LINK} onClick={() => onShow(operation.id)}>
        <Time value={operation.created_at} />
      </button>
      <StatusText tone={operationTone(operation.state)}>{operationState(operation)}</StatusText>
    </span>
  );
}
