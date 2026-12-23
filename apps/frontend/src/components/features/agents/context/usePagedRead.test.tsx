// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { deferred } from '@/test/deferred';
import { usePagedRead } from './usePagedRead';

interface Page {
  rows: string[];
  next_cursor: string | null;
}
type Read = ReturnType<typeof deferred<Page | null>> & {
  list: string;
  cursor?: string;
  signal: AbortSignal;
};
let reads: Read[] = [];
beforeEach(() => {
  reads = [];
});
afterEach(cleanup);

const page = (rows: string, next_cursor: string | null = null): Page => ({
  rows: rows.split(' '),
  next_cursor,
});
const answer = (at: number, value: Page) => act(async () => reads[at].resolve(value));
const fail = (at: number) => act(async () => reads[at].reject(new Error('offline')));

function open() {
  const hook = renderHook(
    ({ list, revision }) =>
      usePagedRead<Page>(list, revision, (cursor, signal) => {
        const read = { ...deferred<Page | null>(), list, cursor, signal };
        reads.push(read);
        return read.promise;
      }),
    { initialProps: { list: 'a', revision: '1' } },
  );
  const rows = () => hook.result.current.pages.flatMap((one) => one.rows);
  const more = () => act(async () => void hook.result.current.loadMore());
  return { ...hook, rows, more };
}

/** A list with two of its three pages shown. */
async function twoPages() {
  const list = open();
  await answer(0, page('1 2', 'p2'));
  await list.more();
  await answer(1, page('3 4', 'p3'));
  expect(list.rows()).toEqual(['1', '2', '3', '4']);
  return list;
}

it('keeps its rows through a new revision until as many pages have been read again', async () => {
  const { rows, rerender, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  expect(rows()).toEqual(['1', '2', '3', '4']);
  expect(result.current.loading).toBe(false);
  await answer(2, page('0 1', 'q2'));
  expect(rows()).toEqual(['1', '2', '3', '4']);
  await answer(3, page('2 3', 'q3'));
  expect(rows()).toEqual(['0', '1', '2', '3']);
  expect(reads.map((read) => read.cursor)).toEqual([undefined, 'p2', undefined, 'q2']);
  expect(result.current.hasMore).toBe(true);
});

it('keeps its rows when reading them again fails, first page or later', async () => {
  const { rows, rerender, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  await fail(2);
  expect(rows()).toEqual(['1', '2', '3', '4']);
  expect(result.current.error).toBe(true);
  rerender({ list: 'a', revision: '3' });
  await answer(3, page('0 1', 'q2'));
  await fail(4);
  expect(rows()).toEqual(['1', '2', '3', '4']);
  expect(result.current.error).toBe(true);
  act(() => result.current.retry());
  expect(rows()).toEqual(['1', '2', '3', '4']);
  await answer(5, page('0 1', 'q2'));
  await answer(6, page('2 3', 'q3'));
  expect(rows()).toEqual(['0', '1', '2', '3']);
  expect(result.current.error).toBe(false);
});

it('brings the next page asked for while its rows are read again', async () => {
  const { rows, rerender, more, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  await more();
  expect(result.current.loadingMore).toBe(true);
  await answer(2, page('0 1', 'q2'));
  await answer(3, page('2 3', 'q3'));
  await answer(4, page('4 5'));
  expect(rows()).toEqual(['0', '1', '2', '3', '4', '5']);
  expect(result.current.loadingMore).toBe(false);
});

it('offers the next page again when the read that was to bring it fails', async () => {
  const { rows, rerender, more, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  await more();
  await fail(2);
  expect(result.current.moreError).toBe(true);
  expect(result.current.loadingMore).toBe(false);
  await more();
  expect(reads[3].cursor).toBe('p3');
  await answer(3, page('5'));
  expect(rows()).toEqual(['1', '2', '3', '4', '5']);
  expect(result.current.moreError).toBe(false);
});

it('drops everything for another list, and reads that one from its first page', async () => {
  const { rows, rerender, result } = await twoPages();
  rerender({ list: 'b', revision: '1' });
  expect(rows()).toEqual([]);
  expect(result.current.loading).toBe(true);
  expect(reads.slice(2).map(({ list, cursor }) => [list, cursor])).toEqual([['b', undefined]]);
  // Back before the other list answered, the first one starts over too.
  rerender({ list: 'a', revision: '1' });
  expect(rows()).toEqual([]);
  await fail(3);
  expect(result.current.error).toBe(true);
});

it('lands a read slower than the revisions, then reads once more for all of them', async () => {
  const { rows, rerender, more, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  await more();
  rerender({ list: 'a', revision: '3' });
  await answer(2, page('0 1', 'q2'));
  rerender({ list: 'a', revision: '4' });
  expect(result.current.loadingMore).toBe(true);
  await answer(3, page('2 3', 'q3'));
  await answer(4, page('4 5', 'q4'));
  expect(rows()).toEqual(['0', '1', '2', '3', '4', '5']);
  expect(result.current.loadingMore).toBe(false);

  // One more, as deep as what is shown now.
  expect(reads).toHaveLength(6);
  await answer(5, page('a 0', 'r2'));
  await answer(6, page('1 2', 'r3'));
  await answer(7, page('3 4', 'r4'));
  expect(rows()).toEqual(['a', '0', '1', '2', '3', '4']);
  expect(reads).toHaveLength(8);
});

it('carries the page asked for over when the read that was to bring it fails and is due again', async () => {
  const { rows, rerender, more, result } = await twoPages();
  rerender({ list: 'a', revision: '2' });
  await more();
  rerender({ list: 'a', revision: '3' });
  await fail(2);
  expect(result.current.error).toBe(false);
  expect(result.current.loadingMore).toBe(true);
  await answer(3, page('0 1', 'q2'));
  await answer(4, page('2 3', 'q3'));
  await answer(5, page('4 5'));
  expect(rows()).toEqual(['0', '1', '2', '3', '4', '5']);
});

it('replaces a read that has not been answered for 30 seconds at the next revision', async () => {
  vi.useFakeTimers();
  try {
    const { rows, rerender } = await twoPages();
    rerender({ list: 'a', revision: '2' });
    vi.setSystemTime(Date.now() + 29_000);
    rerender({ list: 'a', revision: '3' });
    expect(reads).toHaveLength(3);
    vi.setSystemTime(Date.now() + 1_000);
    rerender({ list: 'a', revision: '4' });
    expect(reads).toHaveLength(4);
    expect(reads[2].signal.aborted).toBe(true);
    await answer(2, page('old'));
    expect(rows()).toEqual(['1', '2', '3', '4']);
  } finally {
    vi.useRealTimers();
  }
});
