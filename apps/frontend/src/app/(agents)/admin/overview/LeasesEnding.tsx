'use client';

import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';

import { SERVERS_HREF, serverHref } from '../serverName';
import { timeTitle } from '../shared';
import { LIST_ROW, OverviewPart } from './OverviewPart';
import { LEASE_SOON_MS, leaseLeft, soonestLeases } from './present';
import type { OverviewServers } from './servers';
import type { PartRead } from './useOverview';

const ROWS = 5;

export function LeasesEnding({ read }: { read: PartRead<OverviewServers> }) {
  return (
    <OverviewPart
      title="Leases ending first"
      href={SERVERS_HREF}
      page="Servers"
      read={read}
      loading={<Outline />}
    >
      {({ list }) => <Leases leases={soonestLeases(list, ROWS)} />}
    </OverviewPart>
  );
}

function Leases({
  leases,
}: {
  leases: ReturnType<typeof soonestLeases<OverviewServers['list'][0]>>;
}) {
  const now = Date.now();
  if (leases.length === 0) {
    return (
      <EmptyState className="py-2.5 text-sm leading-5">No server has a lease that ends</EmptyState>
    );
  }
  return (
    <ul>
      {leases.map(({ key, name, expiresAt }) => (
        <li key={key} className={LIST_ROW}>
          <Link
            href={serverHref(key, 'lease')}
            prefetch={false}
            title={name}
            className="ui-focus-ring min-w-0 truncate rounded-sm font-medium text-foreground hover:underline"
          >
            {name}
          </Link>
          <time
            dateTime={expiresAt}
            title={timeTitle(expiresAt)}
            className={`shrink-0 tabular-nums ${Date.parse(expiresAt) - now < LEASE_SOON_MS ? 'text-status-warning' : 'text-secondary'}`}
          >
            {leaseLeft(expiresAt, now)}
          </time>
        </li>
      ))}
    </ul>
  );
}

function Outline() {
  return (
    <div>
      {[0, 1, 2].map((row) => (
        <div key={row} className={LIST_ROW}>
          <Bone className="h-2.5 w-24" />
          <Bone className="h-2.5 w-16" />
        </div>
      ))}
    </div>
  );
}
