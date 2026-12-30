import { dateTime, utcDayName, utcTime } from '@/components/features/admin/dates';
import { Select } from '@/components/ui/Select';

/** The periods that end now, by their length in days. */
export const PERIODS = [
  { value: '1', label: 'Last 24 hours' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
  { value: '365', label: 'Last year' },
];

/** The two ends of a window that a link brought. */
export interface PeriodWindow {
  since?: string | null;
  until?: string | null;
}

/** `26 Dec` or `20 Dec to 26 Dec`: the days a window touches. Its end is not in it. */
export function windowDays({ since, until }: PeriodWindow): string {
  const [first, last] = [Date.parse(since ?? ''), Date.parse(until ?? '') - 1].map((day) =>
    utcDayName(day),
  );
  return first === last ? first : `${first} to ${last}`;
}

/** The ends of a window as `timeTitle` has a time, local and then UTC. */
function windowEnds({ since, until }: PeriodWindow): string {
  const ends = [since, until];
  const local = ends.map((end) => dateTime(end, { seconds: true, zone: true }));
  const utc = ends.map((end) => utcTime(end, { seconds: true }));
  return `${local.join(' to ')}\n${utc.join(' to ')}`;
}

/** `in the last 7 days`, or `from 20 Dec to 26 Dec`, inside a sentence. */
export function periodWords(days: number | null, window: PeriodWindow): string {
  if (days === null) {
    const touched = windowDays(window);
    return touched.includes(' to ') ? `from ${touched}` : `on ${touched}`;
  }
  const label = PERIODS.find(({ value }) => value === String(days))?.label ?? `Last ${days} days`;
  return `in the ${label.charAt(0).toLowerCase()}${label.slice(1)}`;
}

/** A period of a page. A window that a link brought is offered until another is chosen. */
export function Period({
  days,
  window,
  title,
  onChange,
}: {
  /** Null while a linked `window` applies. */
  days: number | null;
  window: PeriodWindow;
  /** What the period holds, on hover. */
  title: string;
  onChange: (days: number) => void;
}) {
  const linked = days === null;
  return (
    <Select
      aria-label="Period"
      title={linked ? windowEnds(window) : title}
      value={linked ? 'linked' : String(days)}
      onValueChange={(next) => {
        if (next !== 'linked') onChange(Number(next));
      }}
      options={linked ? [{ value: 'linked', label: windowDays(window) }, ...PERIODS] : PERIODS}
      className="ui-input w-[8.25rem] shrink-0 px-2.5 text-[13px]"
    />
  );
}
