'use client';

import Link from 'next/link';

import { timeTitle } from '@/components/features/admin/dates';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import type { ComputeOperation } from '@/lib/api/compute';
import { HIGH_FILL, LEASE_FILL } from '@/design/colors/charts';

import { leaseNeedsAttention, leaseOutlook, type LeaseOutlook } from '../hosts/lease';
import { SERVERS_HREF, serverHref } from '../serverName';
import type { PartRead } from '../useAdminRead';
import { OverviewPart } from './OverviewPart';
import { DAY_MS, leaseLeft, leaseWeeks, soonestLeases } from './present';
import type { OverviewServer, OverviewServers } from './servers';

const ROWS = 5;

/**
 * The name, the time axis and what is said of the lease, in line from row to row. The names have as
 * much room as the longest needs, and the axis what they leave.
 */
const COLUMNS =
  'grid grid-cols-[minmax(0,max-content)_minmax(6rem,1fr)_6.5rem] gap-x-3 [@container(min-width:24rem)]:gap-x-4';
const IN_LINE = 'col-span-full grid grid-cols-subgrid';
const ROW = `${IN_LINE} min-h-[3.3125rem] items-center border-b border-border/60 text-sm`;

const OUTLOOK: Record<LeaseOutlook, string> = {
  accountNeedsToken: 'Token needed',
  refused: 'Renewal refused',
  accountRefused: 'Account refused',
  endUnknown: 'End not confirmed',
  renews: 'Renews itself',
  unclear: 'Renewal unclear',
  ends: 'Does not renew',
  released: 'Being released',
};

export function LeasesEnding({
  read,
  operations,
}: {
  read: PartRead<OverviewServers>;
  /** Tell whether a renewal was refused. */
  operations: PartRead<ComputeOperation[]>;
}) {
  return (
    <OverviewPart
      title="Leases ending first"
      href={SERVERS_HREF}
      page="Servers"
      read={read}
      loading={<Outline />}
    >
      {({ list }) => <Leases leases={soonestLeases(list, ROWS)} operations={operations.data} />}
    </OverviewPart>
  );
}

type Lease = OverviewServer & { expiresAt: string };

/** Each lease is a bar from today to its end, all on one axis with a line for each week. */
function Leases({
  leases,
  operations,
}: {
  leases: Lease[];
  /** Null while they are read, and where they could not be. */
  operations: ComputeOperation[] | null;
}) {
  if (leases.length === 0) {
    return (
      <EmptyState className="py-2.5 text-sm leading-5">No server has a lease that ends</EmptyState>
    );
  }
  const now = Date.now();
  const weeks = leaseWeeks(leases, now);
  return (
    <div className="[container-type:inline-size]">
      <div className={COLUMNS}>
        <ul className={IN_LINE}>
          {leases.map((lease) => (
            <LeaseRow
              key={lease.key}
              lease={lease}
              outlook={lease.allocation && leaseOutlook(lease.allocation, operations, now)}
              weeks={weeks}
              now={now}
            />
          ))}
        </ul>
        <Axis weeks={weeks} />
      </div>
    </div>
  );
}

function LeaseRow({
  lease: { key, name, expiresAt },
  outlook,
  weeks,
  now,
}: {
  lease: Lease;
  /** Null while it is not known. */
  outlook: LeaseOutlook | null;
  weeks: number;
  now: number;
}) {
  const left = Date.parse(expiresAt) - now;
  const share = Math.min(1, Math.max(0, left / (weeks * 7 * DAY_MS)));
  const act = leaseNeedsAttention(outlook, left);
  return (
    <li className={`relative ${ROW}`}>
      <Link
        href={serverHref(key, 'lease')}
        prefetch={false}
        title={`${name}\nLease ends ${timeTitle(expiresAt)}`}
        className="ui-focus-ring min-w-0 truncate rounded-sm font-medium text-foreground after:absolute after:inset-0 hover:underline"
      >
        {name}
      </Link>
      <span
        aria-hidden
        className="flex items-center self-stretch"
        style={{
          background: `repeating-linear-gradient(90deg, rgb(var(--ui-border)) 0 1px, transparent 1px calc((100% - 1px) / ${weeks}))`,
        }}
      >
        <span
          data-lease-bar
          className={`h-2 min-w-0.5 transition-[width,background-color] duration-gentle ease-spring-gentle ${share < 1 ? 'rounded-r-full' : ''} ${act ? HIGH_FILL : LEASE_FILL}`}
          style={{ width: `${share * 100}%` }}
        />
      </span>
      <span
        className={`text-right leading-[1.125rem] tabular-nums ${act ? 'text-status-warning' : 'text-foreground'}`}
      >
        <time dateTime={expiresAt}>{leaseLeft(expiresAt, now)}</time>
        <span className={`block min-h-4 text-xs leading-4 ${act ? '' : 'text-muted'}`}>
          {outlook && OUTLOOK[outlook]}
        </span>
      </span>
    </li>
  );
}

/** A narrow axis has room for its two ends only. */
function Axis({ weeks }: { weeks: number }) {
  return (
    <div aria-hidden className={`${IN_LINE} mt-1.5 text-xs leading-4 text-muted`}>
      <span className="relative col-start-2 h-4">
        {Array.from({ length: weeks + 1 }, (_, week) => (
          <span
            key={week}
            className={`absolute whitespace-nowrap ${
              week === 0
                ? 'left-0'
                : week === weeks
                  ? 'right-0'
                  : 'hidden -translate-x-1/2 [@container(min-width:33rem)]:block'
            }`}
            style={week > 0 && week < weeks ? { left: `${(week / weeks) * 100}%` } : undefined}
          >
            {week === 0 ? 'Today' : `${week * 7} days`}
          </span>
        ))}
      </span>
    </div>
  );
}

function Outline() {
  return (
    <div className="[container-type:inline-size]">
      <div className={COLUMNS}>
        {[0, 1, 2].map((row) => (
          <div key={row} className={ROW}>
            <Bone className="h-2.5 w-20" />
            <Bone className="h-2 w-2/3" />
            <Bone className="h-2.5 w-16 justify-self-end" />
          </div>
        ))}
      </div>
    </div>
  );
}
