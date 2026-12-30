import { describe, expect, it } from 'vitest';

import type { SettingField } from '@/components/features/admin/values/types';

import { recordedInWords, recordedValue } from './recorded';

const field = (over: Partial<SettingField>): SettingField => ({
  document: 'application',
  key: 'a_setting',
  label: 'A setting',
  path: ['Tasks', 'Limits'],
  kind: 'number',
  default: 4,
  ...over,
});

describe('a recorded value in words', () => {
  it('says what no value means, which is not the same for each document', () => {
    // Not which value that was: the default may have been another one then.
    expect(recordedInWords(field({}), null)).toBe('Default');
    expect(recordedInWords(field({}), 4)).toBe('4');
    const own = field({ document: 'server', host: 'runner-a' });
    expect(recordedInWords(own, null)).toBe('As every server');
    const unset = 'The number from its installation';
    expect(recordedInWords({ ...own, default: '', unset }, null)).toBe(unset);
    expect(recordedInWords(undefined, null)).toBe('Not set');
  });

  it('writes a list as its entries, and takes it back as them', () => {
    const list = field({ kind: 'list', default: [] });
    expect(recordedInWords(list, 'org/a,org/b')).toBe('org/a, org/b');
    expect(recordedValue(list, 'org/a, org/b')).toEqual(['org/a', 'org/b']);
    expect(recordedValue(list, null)).toBeNull();
  });
});
