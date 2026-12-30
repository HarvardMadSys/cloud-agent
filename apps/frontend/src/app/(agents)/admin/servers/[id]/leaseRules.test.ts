import { describe, expect, it } from 'vitest';

import type { SavedAt, SettingField, SettingValue } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import { renewalPolicy } from '@/test/compute';
import { SERVER_SETTINGS } from '@/test/settings';

import { toField } from '../../settings/catalogue';
import { changesWith, leaseRefusals, refusedTogether } from './leaseRules';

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

  it('say the time that does not fit at the one that was changed', () => {
    const place = { document: 'lease', allocation: 'allocation-1' };
    const fields = SERVER_SETTINGS.lease
      .flatMap(({ settings }) => settings)
      .map((definition) => ({ ...toField(definition, []), ...place }));
    const saved = new Map(
      fields.map((one) => [idOf(one), { value: one.default, revision: 1 } as SavedAt]),
    );
    const refused = (key: string, to: number | null) =>
      refusedTogether(
        { catalogue: { fields, when: new Map() }, saved, nodes: new Map(), lease: [] },
        [{ ...place, key, from: 0, to, revision: 1 }],
      );
    expect(refused('stop_new_groups_before_seconds', 14_400)).toEqual({
      [idOf({ ...place, key: 'stop_new_groups_before_seconds' })]:
        'Must be shorter than Ask before the end, which is 1 hour.',
    });
    expect(refused('stop_new_groups_before_seconds', null)).toEqual({});
  });
});
