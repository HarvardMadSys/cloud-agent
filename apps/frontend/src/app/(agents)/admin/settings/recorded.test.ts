import { describe, expect, it } from 'vitest';

import type { SettingField } from '@/components/features/admin/values/types';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { recordNames } from '../audit/recordNames';
import { changeInWords, recordedInWords, recordedValue } from './recorded';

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

  it('says what was saved, whatever the deployment has for it now', () => {
    const given = { value: 'service-node.example.org', source: 'Set by the environment.' };
    const address = field({ kind: 'text', default: '', given });
    expect(recordedInWords(address, '')).toBe('Not set');
    expect(recordedInWords(address, null)).toBe('Not set');
    expect(recordedInWords(address, 'node.example.org')).toBe('node.example.org');
    const file = { value: 'From a file', source: 'Set by the key file.' };
    const key = field({ kind: 'secret', default: '', given: file });
    const removed = { secret: true, previous: true, value: false } as SettingChange;
    expect(changeInWords(key, removed)).toEqual(['Set', 'Cleared']);
    const added = { ...removed, previous: false, value: true };
    expect(changeInWords(key, added)).toEqual(['Not set', 'Set']);
  });

  it('names what a value is the ID of, and no other text that is the same', () => {
    const names = recordNames(new Map([['runner-a', { name: 'hazel' }]]), []);
    const place = field({ kind: 'choice', default: '', choices: [{ value: '', label: 'Any' }] });
    expect(recordedInWords(place, 'runner-a', { names })).toBe('hazel');
    expect(recordedInWords(place, 'runner-b', { names })).toBe('runner-b');
    expect(recordedInWords(place, '', { names })).toBe('Any');
    const text = field({ kind: 'text', default: '' });
    expect(recordedInWords(text, 'runner-a', { names })).toBe('runner-a');
  });

  it('leaves out why something cannot be chosen now', () => {
    const gone = new Set(['key-b']);
    const used = { id: 'key-a', name: 'Lab key', provider_id: 'existing_ssh' };
    const names = recordNames(new Map(), [used], { gone });
    const choices = [
      { value: '', label: 'Not set' },
      { value: 'key-a', label: 'Lab key (refused)', name: 'Lab key', disabled: true },
      { value: 'key-b', label: 'A key that is no longer saved' },
    ];
    const key = field({ key: 'ssh_connection_id', kind: 'choice', default: '', choices });
    expect(recordedInWords(key, 'key-a', { names })).toBe('Lab key');
    expect(recordedInWords(key, 'key-b', { names })).toBe('key-b (removed)');
    expect(recordedInWords(key, '', { names })).toBe('Not set');
    const setups = field({ kind: 'list', default: [], choices });
    expect(recordedInWords(setups, 'key-a', { names })).toBe('Lab key');
  });

  it('writes a list as its entries, and takes it back as them', () => {
    const list = field({ kind: 'list', default: [] });
    expect(recordedInWords(list, 'org/a,org/b')).toBe('org/a, org/b');
    expect(recordedValue(list, 'org/a, org/b')).toEqual(['org/a', 'org/b']);
    expect(recordedValue(list, null)).toBeNull();
  });
});
