'use client';

import type { ReactNode } from 'react';

import { Bone } from '@/components/ui/Bone';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import type { AdminOverview } from '@/lib/api/adminOverview';
import type { AdminUsageProvidedCost } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';

import { EMPTY_VALUE } from '../console';
import { SERVERS_HREF } from '../serverName';
import { number } from '../shared';
import { reportedTokens } from '../usage/dashboard';
import { hasNoPrice } from '../usage/dashboard';
import { costHint } from '../usage/Headline';
import type { SandboxObservation } from '../sandboxes/present';
import { isIdle } from '../sandboxes/sandboxKinds';
import { useSilentHosts } from '../sandboxes/useSilentHosts';
import { isOnline, RUNNING_HREF, SANDBOXES_HREF, USAGE_DAYS, usageHref } from './present';
import type { OverviewServer } from './servers';
import type { OverviewReads, PartRead } from './useOverview';

interface Shown {
  value: ReactNode;
  unit?: string;
  note: string;
  title?: string;
}

const NO_READING = {
  value: <span className={EMPTY_VALUE}>—</span>,
  note: 'No reading',
};

/** One figure and the list behind it. Its place is the same while its read is still coming. */
function Figure<T>({
  label,
  href,
  read,
  children,
}: {
  label: string;
  href: string;
  read: PartRead<T>;
  children: (data: T) => Shown;
}) {
  if (read.data !== null) return <Stat label={label} href={href} {...children(read.data)} />;
  if (read.error !== null) return <Stat label={label} {...NO_READING} />;
  return (
    <Stat
      label={label}
      value={
        <span className="flex h-7 items-center">
          <Bone className="h-5 w-16" />
        </span>
      }
      note={
        <span className="flex h-5 items-center">
          <Bone className="h-3 w-20" />
        </span>
      }
    />
  );
}

/** "1 paused, 1 offline". */
function serversNote(servers: OverviewServer[]): string {
  if (servers.length === 0) return 'None added';
  const others = new Map<string, number>();
  for (const server of servers) {
    if (isOnline(server)) continue;
    const status = server.status.replace(/ · .*/, '').toLowerCase();
    others.set(status, (others.get(status) ?? 0) + 1);
  }
  if (others.size === 0) return servers.length === 1 ? 'Online' : 'All online';
  return [...others].map(([status, count]) => `${number(count)} ${status}`).join(', ');
}

function turnsNow(
  { running, waiting }: NonNullable<AdminOverview['turns']>,
  atOnce: number | null,
): Shown {
  return {
    value: number(running),
    unit: atOnce === null ? undefined : `of ${number(atOnce)}`,
    note: waiting === 0 ? 'None waiting' : `${number(waiting)} waiting`,
  };
}

const NO_SANDBOXES: SandboxObservation[] = [];
const WEEK = `Last ${USAGE_DAYS} days`;

function costOf(cost: AdminUsageProvidedCost | null): Shown {
  if (cost === null) return NO_READING;
  const value = hasNoPrice(cost) ? NO_READING.value : formatUsd(cost.cost_microusd);
  return { value, title: costHint(cost), note: WEEK };
}

export function Figures({ label, reads }: { label?: string; reads: OverviewReads }) {
  const { overview, servers, sandboxes, week } = reads;
  const usage = usageHref(week.data?.filters ?? null);
  const silent = useSilentHosts(
    sandboxes.data?.sandboxes ?? NO_SANDBOXES,
    sandboxes.data?.appliedAtMs,
  );
  return (
    <StatStrip label={label}>
      <Figure label="Turns running" href={RUNNING_HREF} read={overview}>
        {({ turns }) => (turns ? turnsNow(turns, servers.data?.turnsAtOnce ?? null) : NO_READING)}
      </Figure>
      <Figure label="Sandboxes" href={SANDBOXES_HREF} read={sandboxes}>
        {({ sandboxes: rows }) => {
          const idle = rows.filter(
            ({ sandbox }) => isIdle(sandbox) && !silent.has(sandbox.host),
          ).length;
          return {
            value: number(rows.length),
            note: idle === 0 ? 'None idle' : `${number(idle)} idle`,
          };
        }}
      </Figure>
      <Figure label="Servers online" href={SERVERS_HREF} read={servers}>
        {({ list }) => ({
          value: number(list.filter(isOnline).length),
          unit: `of ${number(list.length)}`,
          note: serversNote(list),
        })}
      </Figure>
      <Figure label="Turns" href={usage} read={week}>
        {({ usage: { summary } }) => ({ value: number(summary.run_count), note: WEEK })}
      </Figure>
      <Figure label="Tokens" href={usage} read={week}>
        {({ usage: { summary } }) => {
          const tokens = reportedTokens(summary);
          return {
            value: compactCount(tokens),
            title: tokens === null ? 'No usage reported yet' : `${number(tokens)} tokens`,
            note: WEEK,
          };
        }}
      </Figure>
      <Figure label="Estimated cost" href={usage} read={week}>
        {({ usage: { provided_cost: cost } }) => costOf(cost)}
      </Figure>
    </StatStrip>
  );
}
