'use client';

import type { HostSettingDefinition } from '@/lib/api/admin';

import { LeasesEnding } from './LeasesEnding';
import { MostActiveUsers } from './MostActiveUsers';
import { RecentChanges } from './RecentChanges';
import { TurnsPerDay } from './TurnsPerDay';
import type { OverviewReads } from './useOverview';

const NO_SERVERS = new Map();

/**
 * The parts under the figures, in one grid, so that both columns start at the same places: two
 * abreast where each is at least 18rem wide, one under another otherwise.
 */
export function LowerParts({
  reads,
  hostSettings,
  userId,
}: {
  reads: OverviewReads;
  hostSettings: HostSettingDefinition[];
  userId: string | null;
}) {
  const names = {
    hostSettings,
    settings: reads.settings.data?.definitions ?? [],
    servers: reads.servers.data?.names ?? NO_SERVERS,
  };
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(18rem,calc((100%_-_3rem)/2))),1fr))] gap-x-12 gap-y-9">
      <TurnsPerDay read={reads.week} />
      <MostActiveUsers read={reads.week} />
      <LeasesEnding read={reads.servers} operations={reads.operations} />
      <RecentChanges read={reads.overview} names={names} userId={userId} />
    </div>
  );
}
