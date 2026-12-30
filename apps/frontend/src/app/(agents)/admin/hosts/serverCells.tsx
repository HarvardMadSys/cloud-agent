'use client';

// What the list of servers says of one server in the same words wherever it is shown: its status,
// and how long its lease has left.

import { timeTitle } from '@/components/features/admin/dates';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import { useLiveClock } from '@/lib/liveClock';

import { LEASE_SOON_MS, leaseLeft } from '../overview/present';
import type { SandboxCount } from './serverStatus';

const TONES: Record<string, StatusTone> = {
  online: 'success',
  offline: 'error',
  failed: 'error',
  'setup stopped': 'error',
  'import stopped': 'error',
  disconnected: 'neutral',
  'not created': 'neutral',
  'release requested': 'neutral',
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

/** How many sandboxes run on a server, and how many are stopped there. */
export function Sandboxes({ count }: { count: SandboxCount | null }) {
  if (count === null) return <span className="text-muted">Not read</span>;
  const { running, stopped } = count;
  if (running + stopped === 0) return <span className="text-muted">None</span>;
  return (
    <span className="whitespace-nowrap">
      {running} running
      {stopped > 0 && (
        <>
          {' · '}
          <span className="text-secondary">{stopped} stopped</span>
        </>
      )}
    </span>
  );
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
