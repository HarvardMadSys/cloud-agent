import { describe, expect, it } from 'vitest';
import { asRecord, asText, isRecord, isTruncatedPayload } from './payload';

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

describe('asText', () => {
  it('returns a string as it is', () => {
    expect(asText('Bash')).toBe('Bash');
    expect(asText('')).toBe('');
    expect(asText('  spaced  ')).toBe('  spaced  ');
  });

  it('spells out numbers and booleans', () => {
    expect(asText(0)).toBe('0');
    expect(asText(42.5)).toBe('42.5');
    expect(asText(Number.NaN)).toBe('NaN');
    expect(asText(true)).toBe('true');
    expect(asText(false)).toBe('false');
  });

  it('reads null and undefined as empty', () => {
    expect(asText(null)).toBe('');
    expect(asText(undefined)).toBe('');
  });

  it('writes objects and arrays as compact JSON', () => {
    expect(asText({ command: 'ls', args: ['-l'] })).toBe('{"command":"ls","args":["-l"]}');
    expect(asText([1, 'two'])).toBe('[1,"two"]');
    expect(asText({})).toBe('{}');
  });

  it('reads a value JSON cannot write as empty', () => {
    const cycle: Record<string, unknown> = { name: 'loop' };
    cycle.self = cycle;
    expect(asText(cycle)).toBe('');
    expect(asText({ size: BigInt(1) })).toBe('');
  });
});

describe('isTruncatedPayload', () => {
  it('is true when the payload is marked truncated', () => {
    expect(isTruncatedPayload({ truncated: true })).toBe(true);
  });

  it('is true when the payload carries a truncation notice, even an empty one', () => {
    expect(isTruncatedPayload({ truncation_notice: 'Output cut at 64 KB.' })).toBe(true);
    expect(isTruncatedPayload({ truncation_notice: '' })).toBe(true);
  });

  it('is false for any other marking', () => {
    expect(isTruncatedPayload({})).toBe(false);
    expect(isTruncatedPayload({ truncated: false })).toBe(false);
    expect(isTruncatedPayload({ truncated: 'true' })).toBe(false);
    expect(isTruncatedPayload({ truncated: 1 })).toBe(false);
    expect(isTruncatedPayload({ truncation_notice: null })).toBe(false);
    expect(isTruncatedPayload({ truncation_notice: { text: 'cut' } })).toBe(false);
  });
});
