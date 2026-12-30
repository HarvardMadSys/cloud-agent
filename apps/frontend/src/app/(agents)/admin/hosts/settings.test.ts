import { describe, expect, it } from 'vitest';

import { formatSettingValue } from './settings';

const TIMEOUT = { unit: 'seconds' };
const IMPORT = { unit: 'MiB' };
const INPUT = { unit: 'KiB' };
const SESSIONS = { unit: 'count' };
const CPU = { unit: 'millicores' };

describe('formatSettingValue', () => {
  it('uses the largest whole unit', () => {
    expect(formatSettingValue(TIMEOUT, 86400)).toBe('1 d');
    expect(formatSettingValue(TIMEOUT, 28800)).toBe('8 h');
    expect(formatSettingValue(TIMEOUT, 1800)).toBe('30 min');
    expect(formatSettingValue(TIMEOUT, 90)).toBe('90 s');
    expect(formatSettingValue(TIMEOUT, 15.5)).toBe('15.5 s');
    expect(formatSettingValue(IMPORT, 4096)).toBe('4 GiB');
    expect(formatSettingValue(IMPORT, 1500)).toBe('1500 MiB');
    expect(formatSettingValue(INPUT, 32)).toBe('32 KiB');
    expect(formatSettingValue(SESSIONS, 64)).toBe('64');
    expect(formatSettingValue(CPU, 2000)).toBe('2 vCPU');
    expect(formatSettingValue(CPU, 1250)).toBe('1.25 vCPU');
    expect(formatSettingValue(CPU, 101)).toBe('0.101 vCPU');
  });
});
