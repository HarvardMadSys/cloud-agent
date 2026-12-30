'use client';

// What the list of servers says of one server in the same words wherever it is shown: its status,
// and how long its lease has left.

import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import { useLiveClock } from '@/lib/liveClock';

import { LEASE_SOON_MS, leaseLeft } from '../overview/present';
import { timeTitle } from '../shared';

const TONES: Record<string, StatusTone> = {
  online: 'success',
  offline: 'error',
  failed: 'error',
  disconnected: 'neutral',
  'not created': 'neutral',
  released: 'neutral',
  disabled: 'neutral',
};

/** A server's status in words, with its dot: amber for anything between working, down and gone. */
export function State({ label }: { label: string }) {
  return (
    <StatusText tone={TONES[label.toLowerCase()] ?? 'warning'}>
      {label.charAt(0).toUpperCase() + label.slice(1)}
    </StatusText>
  );
}

/** A `State` whose words may say how long ago something started. */
export function LiveState({ read }: { read: () => string }) {
  return <State label={useLiveClock(read)} />;
}

/** A lease by its end, and how many machines it is for. */
export interface ServerLease {
  expiresAt: string;
  nodes: number;
  /** It is to renew itself, and nothing is asked for it until an administrator acts. */
  waits?: boolean;
}

function LeaseEnd({ expiresAt, waits = false }: Omit<ServerLease, 'nodes'>) {
  const soon = useLiveClock(() => Date.parse(expiresAt) - Date.now() < LEASE_SOON_MS);
  const text = useLiveClock(() => leaseLeft(expiresAt, Date.now()));
  return (
    <span className={soon || waits ? 'text-status-warning' : ''} title={timeTitle(expiresAt)}>
      {text}
    </span>
  );
}

/** When a lease ends, in amber once that is soon or it waits; `none` for a server without one. */
export function Lease({ lease, none = 'None' }: { lease?: ServerLease; none?: string }) {
  if (!lease) return <span className="text-muted">{none}</span>;
  return (
    <span className="whitespace-nowrap">
      <LeaseEnd expiresAt={lease.expiresAt} waits={lease.waits} />
      {lease.nodes > 1 && <span className="text-muted"> · {lease.nodes} nodes</span>}
    </span>
  );
}
