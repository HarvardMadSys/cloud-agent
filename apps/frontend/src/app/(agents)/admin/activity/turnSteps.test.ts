import { describe, expect, it } from 'vitest';

import { inYear } from '@/test/inYear';

import { queryFromSelection, rowsOf, selectionFromQuery, withDays, withPicked } from './filters';
import {
  heldTo,
  holdsPicked,
  isPicked,
  pickedOf,
  stepHours,
  stepLabels,
  stepName,
  turnSteps,
} from './turnSteps';
import { selectionKey } from '../reads/selectionKey';

inYear(2026);

const DAY = 86_400_000;
const until = '2026-12-29T14:30:00Z';
const back = (days: number) => new Date(Date.parse(until) - days * DAY).toISOString();
const week = (counts: { since: string; turns: number; failed: number }[] = []) => ({
  since: back(7),
  until,
  step_hours: 6,
  counts,
});

describe('the columns of the chart', () => {
  it('are hours of a day, six hours of a week, days of a month and weeks of a year', () => {
    const hours = [1, 7, 30, 90, 365].map((days) => stepHours({ since: back(days), until }));
    expect(hours).toEqual([1, 6, 24, 24, 168]);
  });

  it('cover the period without a gap, and only its ends are partial', () => {
    const steps = turnSteps(
      week([
        { since: '2026-12-22T12:00:00Z', turns: 3, failed: 1 },
        { since: '2026-12-29T12:00:00Z', turns: 2, failed: 0 },
      ]),
      100,
    );
    expect(steps).toHaveLength(29);
    expect(steps.every((step, at) => at === 0 || step.since === steps[at - 1].until)).toBe(true);
    expect(steps.map(({ partial }) => partial).indexOf(true)).toBe(0);
    expect(steps.filter(({ partial }) => partial)).toEqual([steps[0], steps[28]]);
    expect(steps[0]).toMatchObject({ turns: 3, failed: 1 });
    expect(steps[28]).toMatchObject({ turns: 2, failed: 0 });
  });

  it('join where there is room for fewer, and lose no turn', () => {
    const all = Array.from({ length: 28 }, (_, at) => ({
      since: new Date(Date.parse('2026-12-22T12:00:00Z') + at * 6 * 3_600_000).toISOString(),
      turns: at + 1,
      failed: at % 2,
    }));
    for (const most of [40, 15, 8, 4, 1]) {
      const steps = turnSteps(week(all), most);
      expect(steps.length).toBeLessThanOrEqual(most === 1 ? 2 : most);
      expect(steps.reduce((sum, { turns }) => sum + turns, 0)).toBe(406);
      expect(steps.reduce((sum, { failed }) => sum + failed, 0)).toBe(14);
    }
  });

  it('are named by their day and hours, and labelled where a day starts', () => {
    const steps = turnSteps(week(), 100);
    expect(stepName(steps[0])).toBe('22 Dec, 12:00 to 18:00');
    // The last hours of a day end at midnight.
    expect(stepName(steps[1])).toBe('22 Dec, 18:00 to 00:00');
    expect(stepLabels(steps, 1000).map(({ text }) => text)).toEqual([
      '23 Dec',
      '24 Dec',
      '25 Dec',
      '26 Dec',
      '27 Dec',
      '28 Dec',
      '29 Dec',
    ]);
    expect(stepLabels(steps, 200).length).toBeLessThan(5);
    const [day] = turnSteps({ ...week(), step_hours: 24 }, 100);
    expect(stepName(day)).toBe('22 Dec');
  });
});

describe('the hours that were pressed', () => {
  const [first, second] = turnSteps(week(), 100);

  it('hold the rows to themselves within the period', () => {
    const filters = { since: back(7), until, user_id: 'ada' };
    expect(heldTo(filters, null)).toBe(filters);
    expect(heldTo(filters, pickedOf(first))).toEqual({
      since: back(7),
      until: '2026-12-22T18:00:00.000Z',
      user_id: 'ada',
    });
    expect(isPicked(first, pickedOf(first))).toBe(true);
    expect(isPicked(second, pickedOf(first))).toBe(false);
  });

  it('are kept under the same name while the period moves with now', () => {
    const hours = pickedOf(turnSteps(week(), 100).at(-1)!);
    const of = (now: string) =>
      rowsOf(withPicked(selectionFromQuery('level=turns&days=7', new Date(now)), hours));
    const [before, after] = [of(until), of(new Date(Date.parse(until) + 60_000).toISOString())];
    expect(after.filters.until).not.toBe(before.filters.until);
    expect(selectionKey(after.days, after.filters)).toEqual(
      selectionKey(before.days, before.filters),
    );
    const other = rowsOf(withPicked(selectionFromQuery('level=turns&days=7'), pickedOf(first)));
    expect(other.days).not.toBe(before.days);
  });

  it('end with a press on the column that holds them, and not on one of several', () => {
    const both = { since: pickedOf(first).since, until: pickedOf(second).until };
    expect(isPicked(first, both)).toBe(true);
    expect(holdsPicked(first, both)).toBe(false);
    expect(holdsPicked(first, pickedOf(first))).toBe(true);
  });

  it('stay in the address, keep the other filters and end with the period', () => {
    const now = new Date(until);
    const picked = withPicked(selectionFromQuery('level=turns&days=7&state=failed', now), {
      ...pickedOf(second),
    });
    const query = queryFromSelection(picked)!;
    expect(selectionFromQuery(query, now)).toEqual(picked);
    expect(rowsOf(picked)).toMatchObject({ filters: { state: 'failed' } });
    expect(withDays(picked, 30).picked).toBeNull();
    expect(selectionFromQuery('level=turns&from=soon&to=later', now)).toMatchObject({
      picked: null,
      error: null,
    });
  });
});
