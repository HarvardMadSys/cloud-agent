import { listDay } from '@/components/features/admin/list/listTime';
import { Select } from '@/components/ui/Select';
import type { AdminRunFilters } from '@/lib/api/adminRuns';

import { dateTime } from '../shared';
import { withDays, type ActivitySelection } from './filters';

const PERIODS = [
  { value: '1', label: 'Last 24 hours' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
  { value: '365', label: 'Last year' },
];

/** The UTC day of an instant, as Usage draws its days. */
function utcDay(time: number): string {
  const at = new Date(time);
  return listDay(new Date(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()));
}

/** `26 Dec` or `20 Dec to 26 Dec`: the days a linked window touches. Its end is not in it. */
function linkedDays({ since, until }: AdminRunFilters): string {
  const [first, last] = [utcDay(Date.parse(since ?? '')), utcDay(Date.parse(until ?? '') - 1)];
  return first === last ? first : `${first} to ${last}`;
}

/** The exact ends of a linked window, local and then UTC. */
function linkedEnds({ since, until }: AdminRunFilters): string {
  const ends = (utc: boolean) => `${dateTime(since, { utc })} to ${dateTime(until, { utc })}`;
  return `${ends(false)}\n${ends(true)}`;
}

/** When the turns were created. A window that a link brought is offered until another is chosen. */
export function Period({
  view: { days, filters },
  select,
}: {
  view: ActivitySelection;
  select: (change: (current: ActivitySelection) => ActivitySelection) => void;
}) {
  const linked = days === null;
  return (
    <Select
      aria-label="Period"
      title={linked ? linkedEnds(filters) : 'When the turns were created'}
      value={linked ? 'linked' : String(days)}
      onValueChange={(next) => {
        if (next !== 'linked') select((current) => withDays(current, Number(next)));
      }}
      options={linked ? [{ value: 'linked', label: linkedDays(filters) }, ...PERIODS] : PERIODS}
      className="ui-input w-[8.25rem] shrink-0 px-2.5 text-[13px]"
    />
  );
}
