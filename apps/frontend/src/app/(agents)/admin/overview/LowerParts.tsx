'use client';

import { useEffect } from 'react';

import type { HostSettingDefinition } from '@/lib/api/admin';
import { browserSetting } from '@/lib/storedSetting';

import type { RecordNames } from '../audit/recordNames';
import { LeasesEnding } from './LeasesEnding';
import { MOST_USERS, MostActiveUsers } from './MostActiveUsers';
import { RecentChanges } from './RecentChanges';
import { TurnsPerDay } from './TurnsPerDay';
import type { OverviewReads } from './useOverview';

/**
 * How many most active users the week had when it was last read, 0 without a turn. It has about as
 * many the next time, and its outlines are then as tall as what comes.
 */
const useLastUsers = browserSetting(
  'agents.admin.overview.users',
  (saved) => (saved === null ? MOST_USERS : Math.min(MOST_USERS, Number(saved) || 0)),
  String,
);

/**
 * The parts under the figures, in one grid, so that both columns start at the same places: two
 * abreast where each is at least 18rem wide, one under another otherwise.
 */
export function LowerParts({
  reads,
  hostSettings,
  records,
  userId,
}: {
  reads: OverviewReads;
  hostSettings: HostSettingDefinition[];
  records: RecordNames;
  userId: string | null;
}) {
  const [lastUsers, setLastUsers] = useLastUsers();
  const week = reads.week.data?.usage;
  const users = week && (week.summary.run_count === 0 ? 0 : week.by_user.groups.length);
  useEffect(() => {
    if (users !== undefined) setLastUsers(Math.min(MOST_USERS, users));
  }, [users, setLastUsers]);
  const names = {
    hostSettings,
    settings: reads.settings.data?.definitions ?? [],
    records,
  };
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(18rem,calc((100%_-_3rem)/2))),1fr))] gap-x-12 gap-y-9">
      <TurnsPerDay read={reads.week} quiet={lastUsers === 0} />
      <MostActiveUsers read={reads.week} last={lastUsers} />
      <LeasesEnding read={reads.servers} operations={reads.operations} />
      <RecentChanges read={reads.overview} names={names} userId={userId} />
    </div>
  );
}
