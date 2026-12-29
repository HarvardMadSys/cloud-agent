import { listDay } from '@/components/features/admin/list/listTime';
import type { AdminRunCounts, AdminRunFilters } from '@/lib/api/adminRuns';

const HOUR_MS = 3_600_000;
const DAY_HOURS = 24;

/** How many hours a column can hold: whole steps of those that were asked for. */
const STEPS = [1, 2, 3, 6, 12, 24, 48, 72, 96, 168, 336, 672, 1344];

/** Steps are counted from this Monday, as the back end counts them. */
const ORIGIN = Date.UTC(2001, 0, 1);

/** The hours that one column is asked for: an hour of a day, six of a week, a day of a month. */
export function stepHours({ since, until }: AdminRunFilters): number {
  const days = (Date.parse(until ?? '') - Date.parse(since ?? '')) / (DAY_HOURS * HOUR_MS);
  if (days <= 2) return 1;
  if (days <= 10) return 6;
  return days <= 100 ? DAY_HOURS : 7 * DAY_HOURS;
}

/** The turns created from `since` until `until`, both of them the ends of a whole step. */
export interface TurnStep {
  since: number;
  until: number;
  turns: number;
  failed: number;
  /** The window starts or ends within it. */
  partial: boolean;
}

/** Every step of the window in order, those without a turn too, joined until `most` hold it. */
export function turnSteps(counts: AdminRunCounts, most: number): TurnStep[] {
  const [first, last] = [Date.parse(counts.since), Date.parse(counts.until)];
  const startOf = (at: number, length: number) =>
    at - ((((at - ORIGIN) % length) + length) % length);
  const lengths = STEPS.filter((hours) => hours % counts.step_hours === 0).map(
    (hours) => hours * HOUR_MS,
  );
  const length =
    lengths.find((step) => Math.ceil((last - startOf(first, step)) / step) <= most) ??
    lengths.at(-1)!;
  const steps: TurnStep[] = [];
  for (let since = startOf(first, length); since < last; since += length) {
    const until = since + length;
    steps.push({ since, until, turns: 0, failed: 0, partial: since < first || until > last });
  }
  for (const { since, turns, failed } of counts.counts) {
    const step = steps[Math.floor((Date.parse(since) - steps[0].since) / length)];
    if (!step) continue;
    step.turns += turns;
    step.failed += failed;
  }
  return steps;
}

/** The hours that the list is held to, as the address keeps them. */
export interface Picked {
  since: string;
  until: string;
}

export const pickedOf = ({ since, until }: TurnStep): Picked => ({
  since: new Date(since).toISOString(),
  until: new Date(until).toISOString(),
});

export const isPicked = (step: TurnStep, picked: Picked | null): boolean =>
  picked !== null && step.since < Date.parse(picked.until) && step.until > Date.parse(picked.since);

/** Whether the hours picked are this column, or some of its hours. */
export const holdsPicked = (step: TurnStep, picked: Picked | null): boolean =>
  picked !== null &&
  step.since <= Date.parse(picked.since) &&
  step.until >= Date.parse(picked.until);

/** The window that the list reads: the hours picked, no further than the period on either side. */
export function heldTo(filters: AdminRunFilters, picked: Picked | null): AdminRunFilters {
  if (!picked) return filters;
  const later = (a: string, b = a) => (Date.parse(a) > Date.parse(b) ? a : b);
  const earlier = (a: string, b = a) => (Date.parse(a) < Date.parse(b) ? a : b);
  const since = later(picked.since, filters.since);
  const until = earlier(picked.until, filters.until);
  // Hours from before the period, which an old link can name, have rows of their own.
  return Date.parse(since) < Date.parse(until)
    ? { ...filters, since, until }
    : { ...filters, ...picked };
}

/** The UTC day of an instant, as Usage draws its days. */
export function utcDay(time: number): string {
  const at = new Date(time);
  return listDay(new Date(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()));
}

const utcClock = (time: number) => new Date(time).toISOString().slice(11, 16);

/** `28 Dec`, `22 Dec to 28 Dec`, or `28 Dec, 12:00 to 18:00`, all of them in UTC. */
export function stepName(step: { since: number | string; until: number | string }): string {
  const [since, until] = [step.since, step.until].map((end) => new Date(end).getTime());
  const [first, last] = [utcDay(since), utcDay(until - 1)];
  if (first !== last) return `${first} to ${last}`;
  if (until - since >= DAY_HOURS * HOUR_MS) return first;
  return `${first}, ${utcClock(since)} to ${utcClock(until)}`;
}

/** Room for `28 Dec` or `12:00`, and the space after it. */
const LABEL_PX = 48;

/** The dates under the columns, each at its column's left edge: a day where it starts, or hours. */
export function stepLabels(steps: TurnStep[], width: number): { index: number; text: string }[] {
  if (!steps.length) return [];
  const column = width / steps.length;
  const hours = (steps[0].until - steps[0].since) / HOUR_MS;
  const long = steps.length * hours > 3 * DAY_HOURS;
  const hourOf = ({ since }: TurnStep) => new Date(since).getUTCHours();
  const every = hours >= DAY_HOURS ? 0 : long ? DAY_HOURS : 6;
  const named = steps
    .map((step, index) => ({ step, index }))
    .filter(({ step }) => every === 0 || hourOf(step) % every === 0);
  const apart = named.length > 1 ? (named[1].index - named[0].index) * column : width;
  const stride = Math.ceil(LABEL_PX / apart);
  return named
    .filter((_, order) => order % stride === 0)
    .filter(({ index }) => index * column + LABEL_PX <= width || steps.length === 1)
    .map(({ step, index }) => ({
      index,
      text:
        every === 6 && hourOf(step) !== 0
          ? utcClock(step.since)
          : utcDay(step.since).replace(/ \d{4}$/, ''),
    }));
}
