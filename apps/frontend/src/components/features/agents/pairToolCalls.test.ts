import { describe, expect, it } from 'vitest';

import { pairedResult, pairToolCalls } from './pairToolCalls';

interface Row {
  call?: string;
  result?: string;
  n: number;
}

const pair = (rows: Row[]) =>
  pairToolCalls(
    rows,
    (row) => row.call ?? '',
    (row) => row.result ?? '',
  );

describe('pairToolCalls', () => {
  it('counts calls and keeps results in record order, by key', () => {
    const rows = [
      { call: 'a', n: 1 },
      { result: 'a', n: 2 },
      { call: 'a', n: 3 },
      { result: 'b', n: 4 },
      { result: 'a', n: 5 },
      { n: 6 },
    ];
    const { callCounts, resultsByCall } = pair(rows);
    expect([...callCounts]).toEqual([['a', 2]]);
    expect([...resultsByCall]).toEqual([
      ['a', [rows[1], rows[4]]],
      ['b', [rows[3]]],
    ]);
  });

  it('pairs a call recorded once and answered once with its result', () => {
    const answer = { result: 'a', n: 2 };
    expect(pairedResult(pair([{ call: 'a', n: 1 }, answer]), 'a')).toBe(answer);
    expect(pairedResult(pair([{ call: 'a', n: 1 }]), 'a')).toBeUndefined();
  });

  it('pairs no result with a call recorded twice or answered twice', () => {
    const twiceCalled = pair([
      { call: 'a', n: 1 },
      { call: 'a', n: 2 },
      { result: 'a', n: 3 },
    ]);
    const twiceAnswered = pair([
      { call: 'a', n: 1 },
      { result: 'a', n: 2 },
      { result: 'a', n: 3 },
    ]);
    expect(pairedResult(twiceCalled, 'a')).toBeUndefined();
    expect(pairedResult(twiceAnswered, 'a')).toBeUndefined();
  });
});
