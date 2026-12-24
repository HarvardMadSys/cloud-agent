import { describe, expect, it } from 'vitest';
import { asRecord, isRecord, sameValue } from './record';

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

describe('sameValue', () => {
  it('compares lists and records by what they hold', () => {
    const call = () => ({ id: 'call-1', input: { files: ['a.ts', 'b.ts'] }, result: null });
    expect(sameValue(call(), call())).toBe(true);
    expect(sameValue(call(), { ...call(), input: { files: ['a.ts'] } })).toBe(false);
    expect(sameValue(call(), { ...call(), result: 'done' })).toBe(false);
  });

  it('tells a list from a record, and an undefined field from a missing one', () => {
    expect(sameValue([], {})).toBe(false);
    expect(sameValue({ id: undefined }, {})).toBe(false);
    expect(sameValue({ id: undefined }, { name: 'Bash' })).toBe(false);
  });
});
