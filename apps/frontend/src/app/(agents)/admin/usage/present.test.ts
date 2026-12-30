import { describe, expect, it } from 'vitest';

import { number } from '@/app/(agents)/admin/shared';
import {
  activityHref,
  daysOf,
  daysProblem,
  daysWindow,
  openDays,
  PERIODS,
  presetKey,
  runsHref,
  selectionFromQuery,
  usageQuery,
  windowFor,
  windowTimes,
} from '@/app/(agents)/admin/usage/present';
import { inYear } from '@/test/inYear';

inYear(2026);

describe('admin usage window', () => {
  const now = new Date('2026-09-10T12:00:00Z');

  it('builds an absolute window from a preset relative to one instant', () => {
    expect(windowFor(7, now)).toEqual({
      since: '2026-09-03T12:00:00.000Z',
      until: '2026-09-10T12:00:00.000Z',
    });
  });

  it('reads the whitelisted filters back out of a URL', () => {
    expect(
      selectionFromQuery('since=2026-09-01T00:00:00Z&until=2026-09-08T00:00:00Z&model=a').filters,
    ).toEqual({
      since: '2026-09-01T00:00:00Z',
      until: '2026-09-08T00:00:00Z',
      model: 'a',
    });
  });

  it('reports an unusable link instead of quietly widening it', () => {
    // Answering with a default window would describe other runs.
    for (const query of [
      'since=2026-09-01T00:00:00Z',
      'until=2026-09-01T00:00:00Z',
      'since=2026-09-08T00:00:00Z&until=2026-09-01T00:00:00Z',
      'since=2026-09-01T00:00:00Z&until=2026-09-08T00:00:00Z&host=x',
      'model=a',
    ]) {
      const selection = selectionFromQuery(query);
      expect(selection.filters, query).toBeNull();
      expect(selection.error, query).toBeTruthy();
      expect(selection.linked, query).toBe(true);
    }
  });

  it('treats a URL with no selection as no selection, not as an error', () => {
    expect(selectionFromQuery('')).toEqual({ filters: null, error: null, linked: false });
  });

  it('writes the selection as the query it is read from', () => {
    expect(usageQuery({ since: 'a', until: 'b', model: 'm' })).toBe('since=a&until=b&model=m');
  });

  it('names the window by its span, not by the last option clicked', () => {
    // Reporting it as seven days would re-anchor it the next time any other filter changed.
    const oneDay = { since: '2026-09-09T00:00:00.000Z', until: '2026-09-10T00:00:00.000Z' };
    expect(presetKey(oneDay, now)).toBe('custom');
    expect(presetKey(windowFor(30, now), now)).toBe('30');
  });

  it('recognizes its own presets and calls anything else custom', () => {
    const seven = windowFor(7, now);
    expect(presetKey(seven, new Date(now.getTime() + 500))).toBe('7');
    expect(presetKey({ ...seven, since: '2026-08-01T00:00:00Z' }, now)).toBe('custom');
    expect(presetKey({}, now)).toBe('custom');
  });

  it('has one day only where the page offers it', () => {
    expect(presetKey(windowFor(1, now), now, PERIODS)).toBe('1');
    expect(presetKey(windowFor(1, now), now)).toBe('custom');
  });

  it('is of whole UTC days, and ends now while the last is not over', () => {
    const past = { since: '2026-09-03T00:00:00.000Z', until: '2026-09-06T00:00:00.000Z' };
    expect(daysWindow('2026-09-03', '2026-09-05', now)).toEqual(past);
    expect(daysOf(past)).toEqual(['2026-09-03', '2026-09-05']);
    expect(windowTimes(past)).toBeNull();
    expect(openDays(past)).toBeNull();

    const open = { since: '2026-09-09T00:00:00.000Z', until: '2026-09-10T12:00:00.000Z' };
    expect(daysWindow('2026-09-09', '2026-09-10', now)).toEqual(open);
    expect(daysOf(open)).toEqual(['2026-09-09', '2026-09-10']);
    expect(windowTimes(open)).toBe('00:00 to 12:00 UTC');
    expect(openDays(open)).toBe('2026-09-09');
  });

  it('is of two whole days in their order, not after today, and of 90 at most', () => {
    expect(daysProblem('2026-09-10', '2026-09-10', now)).toBeNull();
    expect(daysProblem('2026-06-13', '2026-09-10', now)).toBeNull();
    expect(daysProblem('2026-06-12', '2026-09-10', now)).toBe('Choose at most 90 days.');
    expect(daysProblem('2026-09-10', '2026-09-09', now)).toBe('From is after To.');
    expect(daysProblem('2026-09-10', '2026-09-11', now)).toBe('To is after today, 10 Sep UTC.');
    for (const half of ['', '0202-09-09', '1999-12-31', '12026-09-09'])
      expect(daysProblem(half, '2026-09-10', now)).toBe('Type both days in full.');
  });

  it('names the days that a window touches, and where in them it starts and ends', () => {
    const linked = { since: '2026-09-03T09:30:00Z', until: '2026-09-10T14:00:00Z' };
    expect(daysOf(linked)).toEqual(['2026-09-03', '2026-09-10']);
    expect(windowTimes(linked)).toBe('09:30 to 14:00 UTC');
    expect(openDays(linked)).toBeNull();
  });

  it('keeps every applied filter when linking to a group', () => {
    const filters = {
      since: '2026-09-03T00:00:00Z',
      until: '2026-09-10T00:00:00Z',
      repo: 'org/repo',
    };
    const href = runsHref(filters, { dimension: 'model', value: 'model a/b' })!;
    const params = new URLSearchParams(href.slice(href.indexOf('?') + 1));
    expect(params.get('since')).toBe(filters.since);
    expect(params.get('until')).toBe(filters.until);
    expect(params.get('repo')).toBe('org/repo');
    expect(params.get('model')).toBe('model a/b');
  });

  it('links a day row to that day rather than to the whole selection', () => {
    const href = runsHref(
      { since: '2026-09-03T00:00:00Z', until: '2026-09-10T00:00:00Z' },
      { dimension: 'day', since: '2026-09-04T00:00:00Z', until: '2026-09-05T00:00:00Z' },
    )!;
    const params = new URLSearchParams(href.slice(href.indexOf('?') + 1));
    expect(params.get('since')).toBe('2026-09-04T00:00:00Z');
    expect(params.get('until')).toBe('2026-09-05T00:00:00Z');
  });

  it('opens Activity on the whole selection, leaving out empty filters', () => {
    const href = activityHref({
      since: '2026-09-21T00:00:00.000Z',
      until: '2026-09-28T00:00:00.000Z',
      model: 'glm-5.1',
      repo: '',
    });
    expect(href).toBe(
      '/admin/activity?since=2026-09-21T00%3A00%3A00.000Z&until=2026-09-28T00%3A00%3A00.000Z&model=glm-5.1',
    );
  });

  it('offers no link for an unknown identity or one no filter can express', () => {
    expect(runsHref({}, { dimension: 'model', value: null })).toBeNull();
    expect(runsHref({}, { dimension: 'user_id', value: '' })).toBeNull();
    expect(runsHref({}, { dimension: 'user_id', value: 'x'.repeat(257) })).toBeNull();
    expect(runsHref({}, { dimension: 'day' })).toBeNull();
  });
});

describe('admin count formatting', () => {
  it('renders any finite count, and an absent one as unavailable', () => {
    expect(number(1234)).toBe('1,234');
    expect(number(null)).toBe('Unavailable');
  });
});
