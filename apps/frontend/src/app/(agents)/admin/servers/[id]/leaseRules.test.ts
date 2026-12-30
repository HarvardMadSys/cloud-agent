import { describe, expect, it } from 'vitest';

import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { renewalPolicy } from '@/test/compute';

import { changesWith, leaseRefusals } from './leaseRules';

type Values = Record<string, SettingValue>;

const DEFAULTS = { ...renewalPolicy(), management_mode: 'manage' } as unknown as Values;
const RENEWED = { enabled: true, reason: 'Finish the evaluation' };
const reader = (values: Values) => (key: string) => ({ ...DEFAULTS, ...values })[key];
const field = (key: string, document = 'lease') => ({ document, key }) as SettingField;

describe('what changes with a setting of the lease', () => {
  it.each<[string, SettingValue, Values, Values]>([
    ['enabled', false, { ...RENEWED, rotation_enabled: true }, { rotation_enabled: false }],
    ['enabled', false, RENEWED, {}],
    ['enabled', true, {}, {}],
    [
      'management_mode',
      'observe',
      { ...RENEWED, rotation_enabled: true },
      { enabled: false, rotation_enabled: false },
    ],
    ['management_mode', 'manage', RENEWED, {}],
    ['rotation_enabled', true, {}, { renew_before_seconds: 10_800 }],
    [
      'rotation_enabled',
      true,
      { extend_to_horizon_seconds: 7200 },
      { renew_before_seconds: 10_800, extend_to_horizon_seconds: 14_400 },
    ],
    [
      'rotation_enabled',
      true,
      { renew_before_seconds: 20_000, extend_to_horizon_seconds: 30_000 },
      {},
    ],
    ['rotation_enabled', false, {}, {}],
    ['reason', '', RENEWED, {}],
  ])('%s to %s', (key, to, values, also) => {
    expect(changesWith(field(key), to, reader(values))).toEqual(also);
  });

  it('is nothing for a setting of the server', () => {
    const replaced = reader({ ...RENEWED, rotation_enabled: true });
    expect(changesWith(field('enabled', 'server'), false, replaced)).toEqual({});
  });
});

describe('values that do not go together', () => {
  it.each<[string, Values, string[]]>([
    ['the defaults', {}, []],
    ['renewed with a reason', RENEWED, []],
    [
      'asking at the end that is asked for',
      { extend_to_horizon_seconds: 3600 },
      ['renew_before_seconds'],
    ],
    [
      'refusing sandboxes before asking',
      { stop_new_groups_before_seconds: 3600 },
      ['renew_before_seconds'],
    ],
    [
      'refusing turns before sandboxes',
      { stop_claims_before_seconds: 1801 },
      ['renew_before_seconds'],
    ],
    ['refusing both at once', { stop_claims_before_seconds: 1800 }, []],
    ['no reason', { enabled: true, reason: '  ' }, ['reason']],
    ['a lease that is watched', { ...RENEWED, management_mode: 'observe' }, ['enabled']],
    ['a replacement without a type', { ...RENEWED, rotation_enabled: true }, ['rotation_enabled']],
    [
      'a replacement without renewal',
      { rotation_enabled: true, node_types: ['r6615'] },
      ['rotation_enabled'],
    ],
    ['a replacement with both', { ...RENEWED, rotation_enabled: true, node_types: ['r6615'] }, []],
    ['a type twice', { node_types: ['r6615', 'r6615'] }, ['node_types']],
  ])('%s', (_what, values, refused) => {
    expect(Object.keys(leaseRefusals(reader(values)))).toEqual(refused);
  });
});
