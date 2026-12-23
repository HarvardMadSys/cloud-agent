import { describe, expect, it } from 'vitest';
import { asRecord, isRecord } from './record';

describe('isRecord', () => {
  it('accepts objects that are not arrays', () => {
    expect(isRecord({})).toBe(true);
    expect(isRecord({ id: 'call-1' })).toBe(true);
    expect(isRecord(Object.create(null))).toBe(true);
  });

  it('rejects null, arrays and every other kind of value', () => {
    for (const value of [null, undefined, [], [{ id: 'call-1' }], '', 'text', 0, 1, true, false]) {
      expect(isRecord(value)).toBe(false);
    }
  });
});

describe('asRecord', () => {
  it('returns a record as it is', () => {
    const payload = { tool_use_id: 'call-1' };
    expect(asRecord(payload)).toBe(payload);
  });

  it('reads anything else as an empty record', () => {
    for (const value of [null, undefined, [], ['call-1'], '{"id":"call-1"}', 0, 7, true]) {
      expect(asRecord(value)).toEqual({});
    }
  });

  it('gives each caller its own empty record', () => {
    expect(asRecord(null)).not.toBe(asRecord(null));
  });
});
