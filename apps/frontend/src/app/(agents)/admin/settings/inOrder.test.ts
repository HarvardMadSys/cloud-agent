import { describe, expect, it } from 'vitest';

import type { Change, SettingField, ValueRef } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import { SERVER_SETTINGS, SETTINGS_PAGES } from '@/test/settings';

import { toField } from './catalogue';
import { outOfOrder, publishedOrders, renewalOrders } from './inOrder';

const PUBLISHED = [...SETTINGS_PAGES.flatMap(({ groups }) => groups), ...SERVER_SETTINGS.lease];
const FIELDS: SettingField[] = PUBLISHED.flatMap(({ settings }) =>
  settings.map((definition) => toField(definition, [])),
);
const LEASE = renewalOrders((key) => ({ document: 'lease', key }));
const POOL = renewalOrders((key) => ({ document: 'autoscaling', key: `renewal_policy.${key}` }));

/** What is said while `entered` is entered and every other setting has its default. */
function said(document: string, entered: Record<string, number>, orders = LEASE) {
  const changes = Object.keys(entered).map((key) => ({ document, key }) as Change);
  const valueOf = (ref: ValueRef) =>
    entered[ref.key] ?? FIELDS.find((field) => idOf(field) === idOf(ref))?.default;
  const found = outOfOrder(orders, changes, FIELDS, valueOf);
  return Object.fromEntries(
    Object.entries(found).map(([id, message]) => [id.split('/').at(-1), message]),
  );
}

describe('settings of which one has to have more than another', () => {
  it.each<[string, Record<string, number>, Record<string, string>]>([
    ['nothing where all fits', { renew_before_seconds: 7200 }, {}],
    [
      'the time before it',
      { stop_new_groups_before_seconds: 5400 },
      {
        stop_new_groups_before_seconds: 'Must be shorter than Ask before the end, which is 1 hour.',
      },
    ],
    [
      'the time after it',
      { extend_to_horizon_seconds: 3600 },
      { extend_to_horizon_seconds: 'Must be longer than Ask before the end, which is 1 hour.' },
    ],
    [
      'that both may be the same',
      { stop_new_groups_before_seconds: 60 },
      {
        stop_new_groups_before_seconds:
          'Must not be shorter than Refuse turns before the end, which is 5 minutes.',
      },
    ],
    ['nothing of two that may be the same', { stop_claims_before_seconds: 1800 }, {}],
    [
      'the other at both, where both are changed',
      { extend_to_horizon_seconds: 7200, renew_before_seconds: 10_800 },
      {
        extend_to_horizon_seconds: 'Must be longer than Ask before the end, which is 3 hours.',
        renew_before_seconds: 'Must be shorter than Extend by, which is 2 hours.',
      },
    ],
    [
      'the nearest where neither fits',
      {
        renew_before_seconds: 86_400,
        extend_to_horizon_seconds: 82_800,
        stop_new_groups_before_seconds: 172_800,
      },
      {
        renew_before_seconds: 'Must be shorter than Extend by, which is 23 hours.',
        extend_to_horizon_seconds: 'Must be longer than Ask before the end, which is 1 day.',
        stop_new_groups_before_seconds: 'Must be shorter than Ask before the end, which is 1 day.',
      },
    ],
  ])('say %s', (_what, entered, expected) => {
    expect(said('lease', entered)).toEqual(expected);
    // Auto-scaling has the same times, under other keys.
    const ofPool = (values: Record<string, unknown>) =>
      Object.fromEntries(Object.entries(values).map(([key, to]) => [`renewal_policy.${key}`, to]));
    expect(said('autoscaling', ofPool(entered) as Record<string, number>, POOL)).toEqual(
      ofPool(expected),
    );
  });

  it('say it of the limits of tasks, in the units of each', () => {
    const task = (entered: Record<string, number>) =>
      Object.values(said('application', entered, publishedOrders(FIELDS)));
    expect(task({ 'attachments.max_file_bytes': 31_457_280 })).toEqual([
      'Must not be more than Largest upload, which is 20 MiB.',
    ]);
    expect(task({ 'goals.stalled_after_seconds': 30 })).toEqual([
      'Must not be shorter than Start after, which is 1 minute.',
    ]);
    expect(task({ 'skills.max_selection_bytes': 131_072 })).toEqual([]);
  });

  it('say nothing while a number is not one', () => {
    expect(said('lease', { renew_before_seconds: Number.NaN })).toEqual({});
  });
});
