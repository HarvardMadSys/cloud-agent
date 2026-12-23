// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getThreadContextCommands, type ThreadCommandsApi } from '@/lib/api/agents';
import { useCommandPages, type CommandQuery } from './useCommandPages';

vi.mock('@/lib/api/agents', () => ({ getThreadContextCommands: vi.fn() }));
const read = vi.mocked(getThreadContextCommands);
const QUERY: CommandQuery = { filter: 'all', sort: 'latest', q: '', program: null };

/** The server's commands, newest first, paged by the id of the last one given. */
let commands: number;
/** While set, a read waits for it before it answers. */
let gate: Promise<void> | null;

beforeEach(() => {
  vi.useFakeTimers();
  commands = 180;
  gate = null;
  read.mockReset().mockImplementation(async (_job, { cursor, limit = 50 } = {}) => {
    await gate;
    const newest = cursor ? Number(cursor) - 1 : commands;
    const ids = Array.from({ length: Math.min(limit, newest) }, (_, at) => newest - at);
    const last = ids.at(-1) ?? 0;
    return {
      executions: ids.map((id) => ({ id: String(id) })),
      page: { total: commands, next_cursor: last > 1 ? String(last) : null },
    } as unknown as ThreadCommandsApi;
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

async function open() {
  const hook = renderHook(() => useCommandPages('job', 'thread', QUERY, true));
  await act(async () => {});
  const ids = () =>
    hook.result.current.pages.flatMap((page) => page.executions.map((row) => Number(row.id)));
  const more = () => act(async () => hook.result.current.showMore());
  return { ...hook, ids, more };
}
const refresh = () => act(async () => void (await vi.advanceTimersByTimeAsync(5_000)));
/** `count` commands from the newest down, none missing and none twice. */
const newest = (count: number) => Array.from({ length: count }, (_, at) => commands - at);
/** Holds every read until the returned call. */
function hold() {
  let open!: () => void;
  gate = new Promise((resolve) => (open = resolve));
  return () =>
    act(async () => {
      gate = null;
      open();
    });
}

it('keeps the rows Show more brought through a refresh, with the new ones and no gap', async () => {
  const { ids, more, result } = await open();
  await more();
  await more();
  expect(ids()).toEqual(newest(150));
  commands += 7;
  read.mockClear();
  await refresh();
  expect(ids()).toEqual(newest(150));
  // One request covers what three brought.
  expect(read).toHaveBeenCalledTimes(1);
  await more();
  expect(ids()).toEqual(newest(187));
  expect(result.current.more).toBeNull();
});

it('reads a list longer than the server’s largest page in several', async () => {
  commands = 400;
  const { ids, more } = await open();
  for (let page = 1; page < 5; page += 1) await more();
  commands += 3;
  read.mockClear();
  await refresh();
  expect(ids()).toEqual(newest(250));
  expect(read.mock.calls.map(([, query]) => query?.limit)).toEqual([200, undefined]);
});

it('brings the next page asked for during a refresh, after the refreshed rows', async () => {
  const { ids, more, result } = await open();
  commands += 60;
  const release = hold();
  await refresh();
  // A refresh does not take the button away.
  expect(result.current.loading).toBe(false);
  await more();
  expect(result.current.loading).toBe(true);
  await release();
  expect(ids()).toEqual(newest(100));
  expect(result.current.loading).toBe(false);
});

it('still brings it when that refresh fails', async () => {
  const { ids, more } = await open();
  let fail!: (cause: Error) => void;
  read.mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)));
  await refresh();
  await more();
  await act(async () => fail(new Error('offline')));
  expect(ids()).toEqual(newest(100));
});
