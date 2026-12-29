import { Fact, Facts } from '@/components/ui/Facts';
import { LiveText } from '@/lib/liveClock';

import { leaseLeft } from '../../overview/present';

/** How many are on the server, and what becomes of them. */
export function onIt(count: number | null, end: string, reading = false): string {
  if (count === null) return reading ? 'Reading…' : 'Could not be read';
  if (count === 0) return 'None';
  return end ? `${count}, ${end}` : String(count);
}

/** What is on a server that is about to go. */
export function ServerFacts({
  hosts,
  nodes = 1,
  sandboxes,
  turns,
  expiresAt,
}: {
  hosts: string[];
  nodes?: number;
  sandboxes: string;
  turns: string;
  /** Null for a server without a lease; left out where the lease is not only its own. */
  expiresAt?: string | null;
}) {
  return (
    <Facts label="On the server">
      {nodes > 1 && <Fact label="Nodes">{nodes}</Fact>}
      {hosts.length > 1 && <Fact label="Hosts">{hosts.join(', ')}</Fact>}
      <Fact label="Sandboxes">{sandboxes}</Fact>
      <Fact label="Turns running">{turns}</Fact>
      {expiresAt !== undefined && (
        <Fact label="Lease" tone={expiresAt ? 'default' : 'muted'}>
          {expiresAt ? <LiveText read={() => leaseLeft(expiresAt, Date.now())} /> : 'None'}
        </Fact>
      )}
    </Facts>
  );
}
