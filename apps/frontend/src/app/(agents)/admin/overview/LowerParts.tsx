'use client';

import { useEffect } from 'react';

import type { HostSettingDefinition } from '@/lib/api/admin';
import { browserFlag } from '@/lib/storedSetting';

import { applicationSettings } from '../adminReads';
import type { RecordNames } from '../audit/recordNames';
import { LeasesEnding } from './LeasesEnding';
import { MostActiveUsers } from './MostActiveUsers';
import { RecentChanges } from './RecentChanges';
import { TurnsPerDay } from './TurnsPerDay';
import type { OverviewReads } from './useOverview';

/** A service without turns has none the next time either, and its outline is then as short. */
const useQuietWeek = browserFlag('agents.admin.overview.quiet');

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
  const [quiet, setQuiet] = useQuietWeek();
  const turns = reads.week.data?.usage.summary.run_count;
  useEffect(() => {
    if (turns !== undefined) setQuiet(turns === 0);
  }, [turns, setQuiet]);
  const names = {
    hostSettings,
    settings: reads.settings.data ? applicationSettings(reads.settings.data) : [],
    records,
  };
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(18rem,calc((100%_-_3rem)/2))),1fr))] gap-x-12 gap-y-9">
      <TurnsPerDay read={reads.week} quiet={quiet} />
      <MostActiveUsers read={reads.week} quiet={quiet} />
      <LeasesEnding read={reads.servers} operations={reads.operations} />
      <RecentChanges read={reads.overview} names={names} userId={userId} />
    </div>
  );
}
