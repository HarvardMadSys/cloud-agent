import { Bone } from '@/components/ui/Bone';
import { Section } from '@/components/ui/Section';
import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import { HeadlineOutline } from './Headline';
import { RankingOutline } from './Ranking';
import { RANKINGS, UNDER_FIGURES } from './places';

/** Of a full bar, day by day. */
const BARS = ['h-3/5', 'h-2/5', 'h-1/4', 'h-1/2', 'h-4/5', 'h-full', 'h-1/2'];

export function UsageOutline({ filters }: { filters: AdminUsageFilters }) {
  return (
    <>
      <HeadlineOutline filters={filters} />
      <div className={UNDER_FIGURES} />
      <Section title="Per day" actions={<Bone className="h-8 w-64 !rounded-lg" />}>
        <div className="mt-6 flex h-44 items-end border-b border-border pt-6">
          {BARS.map((height, day) => (
            <span key={day} className="flex h-full flex-1 items-end justify-center">
              <Bone className={`w-3/5 max-w-14 !rounded-b-none ${height}`} />
            </span>
          ))}
        </div>
        <div className="mt-1.5 h-4" />
      </Section>
      <div className={RANKINGS}>
        <RankingOutline title="Users" noun="user" />
        <RankingOutline title="Models" noun="model" />
      </div>
    </>
  );
}
