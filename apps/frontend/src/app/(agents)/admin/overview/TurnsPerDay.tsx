'use client';

import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import type { AdminUsageDay } from '@/lib/api/adminUsage';
import { dayBar } from '@/design/colors/charts';

import { countOf, number } from '../shared';
import type { PartRead } from '../useAdminRead';
import { isPartialDay, shortDay } from '../usage/dashboard';
import { OverviewPart } from './OverviewPart';
import { dayTurnsHref, USAGE_DAYS, usageHref } from './present';
import type { UsageRead } from './useOverview';

/** The bars' room with a count over the highest, then the days' names. */
const CHART = 'flex h-[13rem] pt-5 [container-type:inline-size]';
const COLUMN = 'flex min-w-0 flex-1 flex-col items-center justify-end';
const DAY = 'w-full whitespace-nowrap border-t border-border pt-1.5 text-center text-xs leading-4';
const BAR = 'block w-[56%] max-w-14 rounded-t';
const TALLEST_PX = 132;

/** `Dec 22`. In a narrow chart, whose days would touch, the month is said where it starts. */
function DayName({ date, first }: { date: string; first: boolean }) {
  const [month, day] = shortDay(date).split(' ');
  const starts = first || day === '1';
  return (
    <span className={`${DAY} tabular-nums text-muted`}>
      <span className={starts ? '' : 'hidden [@container(min-width:26rem)]:inline'}>{month} </span>
      {day}
    </span>
  );
}

export function TurnsPerDay({ read }: { read: PartRead<UsageRead> }) {
  return (
    <OverviewPart
      title="Turns per day"
      href={usageHref(read.data?.filters ?? null)}
      page="Usage"
      read={read}
      loading={<Outline />}
    >
      {({ usage }) =>
        usage.summary.run_count === 0 ? (
          <EmptyState className="py-2.5 text-sm leading-5">
            No turns in the last {USAGE_DAYS} days
          </EmptyState>
        ) : (
          <Days days={usage.days} />
        )
      }
    </OverviewPart>
  );
}

function Outline() {
  return (
    <div className={CHART}>
      {Array.from({ length: USAGE_DAYS + 1 }, (_, day) => (
        <div key={day} className={COLUMN}>
          <Bone className="h-16 w-[56%] max-w-14 !rounded-b-none" />
          <span className={DAY}>
            <Bone className="mx-auto my-[3px] h-2.5 w-8" />
          </span>
        </div>
      ))}
    </div>
  );
}

/** Each bar is a link to the turns of that UTC day in Activity. Its count is written over it. */
function Days({ days }: { days: AdminUsageDay[] }) {
  const peak = Math.max(1, ...days.map((day) => day.usage.run_count));
  return (
    <ol className={CHART}>
      {days.map((day, index) => {
        const turns = day.usage.run_count;
        const height = turns === 0 ? 0 : Math.max(2, (turns / peak) * TALLEST_PX);
        const partial = isPartialDay(day);
        const name = `${shortDay(day.date)}${partial ? ' (part of the day)' : ''}`;
        return (
          <li key={day.date} className="flex min-w-0 flex-1">
            <Link
              href={dayTurnsHref(day)}
              prefetch={false}
              aria-label={`${name}: ${countOf(turns, 'turn', 'turns')}`}
              title={partial ? `${name}, in UTC` : undefined}
              className={`group ui-focus-ring rounded ${COLUMN}`}
            >
              <span className="mb-1 text-xs leading-4 tabular-nums text-secondary">
                {number(turns)}
              </span>
              <span
                className={`${BAR} transition-colors ${dayBar(index === days.length - 1, partial, height)}`}
                style={{ height }}
              />
              <DayName date={day.date} first={index === 0} />
            </Link>
          </li>
        );
      })}
    </ol>
  );
}
