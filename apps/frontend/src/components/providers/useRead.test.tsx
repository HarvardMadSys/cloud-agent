// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { keptRead } from '@/lib/query/keptRead';
import { held } from '@/test/heldRequest';
import { useRead } from './useRead';

const session = vi.hoisted(() => ({ account: 'alice' as string | undefined }));
vi.mock('./AuthProvider', () => ({ useSignedInAccount: () => session.account }));

const load = vi.fn<(part: string, until: number) => Promise<string[]>>();
/** The end of the time asked for tells no two answers apart. */
const rows = keptRead('use-read-test', (_, part: string, until: number) => load(part, until), {
  key: (part) => [part],
});

/** Each read, to be answered when the test chooses. */
let sent: ReturnType<typeof held<string[]>>[];
const offline = new Error('offline');

beforeEach(() => {
  session.account = 'alice';
  sent = [];
  load.mockImplementation(() => {
    const request = held<string[]>();
    sent.push(request);
    return request.promise;
  });
});
afterEach(() => {
  cleanup();
  clearAccountResources();
  load.mockReset();
});

async function open(part = 'a') {
  const view = renderHook(({ of, until }) => useRead(rows, [of, until]), {
    initialProps: { of: part, until: 1 },
  });
  await act(async () => {});
  return {
    ...view,
    shown: () => view.result.current,
    ask: async (of: string, until = 1) => {
      view.rerender({ of, until });
      await act(async () => {});
    },
    /** Reads again. What `refresh` came back with is there once the read has ended. */
    refresh: async () => {
      const ended: { answer?: string[] | null } = {};
      act(() => void view.result.current.refresh().then((answer) => (ended.answer = answer)));
      await act(async () => {});
      return ended;
    },
    replace: (change: (old: string[] | null) => string[]) =>
      act(async () => view.result.current.replace(change)),
  };
}

const without = (row: string) => (old: string[] | null) => (old ?? []).filter((of) => of !== row);
const and = (row: string) => (old: string[] | null) => [...(old ?? []), row];

it('is loading until the first answer, and shows it at once on the next visit', async () => {
  const first = await open();
  expect(first.shown()).toMatchObject({ data: null, error: null, loading: true });
  await sent[0].answer(['one']);
  expect(first.shown()).toMatchObject({ data: ['one'], error: null, loading: false });
  first.unmount();

  const next = await open();
  expect(next.shown()).toMatchObject({ data: ['one'], loading: false, refreshing: false });
  expect(load).toHaveBeenCalledTimes(2);
  await sent[1].answer(['one', 'two']);
  expect(next.shown().data).toEqual(['one', 'two']);
});

it('sends one read for the views that open together, and shows both its answer', async () => {
  const views = [await open(), await open()];
  expect(load).toHaveBeenCalledTimes(1);
  await sent[0].answer(['one']);
  expect(views.map((view) => view.shown().data)).toEqual([['one'], ['one']]);
});

it('keeps the answer and the error while it reads again, until a read answers', async () => {
  const view = await open();
  await sent[0].answer(['one']);
  for (const failures of [1, 2]) {
    const ended = await view.refresh();
    const error = failures === 1 ? null : offline;
    expect(view.shown()).toMatchObject({ data: ['one'], error, refreshing: true });
    await sent[failures].refuse(offline);
    expect(ended.answer).toBeNull();
    expect(view.shown()).toMatchObject({ data: ['one'], error: offline, failures });
    expect(view.shown()).toMatchObject({ loading: false, refreshing: false });
  }
  const ended = await view.refresh();
  await sent[3].answer(['two']);
  expect(ended.answer).toEqual(['two']);
  expect(view.shown()).toMatchObject({ data: ['two'], error: null, refreshing: false });
});

it('leaves the kept answer as it was when a refresh fails, unless it was forgotten', async () => {
  const first = await open();
  await sent[0].answer(['one']);
  await first.refresh();
  await sent[1].refuse(offline);
  first.unmount();
  const second = await open();
  expect(second.shown()).toMatchObject({ data: ['one'], error: null });
  await sent[2].answer(['one']);

  rows.forget('alice', 'a', 1);
  await second.refresh();
  await sent[3].refuse(offline);
  expect(second.shown()).toMatchObject({ data: ['one'], error: offline });
  second.unmount();
  expect((await open()).shown()).toMatchObject({ data: null, loading: true });
});

it('does not show the failure of an earlier visit while it reads', async () => {
  const first = await open();
  await sent[0].refuse(offline);
  expect(first.shown()).toMatchObject({ data: null, loading: false, failures: 1 });
  first.unmount();
  const next = await open();
  expect(next.shown()).toMatchObject({ error: null, loading: true, failures: 0 });
  await sent[1].refuse(offline);
  expect(next.shown()).toMatchObject({ error: offline, failures: 1 });
});

it('shows what a change left, not the answer of a read sent before it', async () => {
  const view = await open();
  await sent[0].answer(['one', 'two']);
  const ended = await view.refresh();
  await view.replace(without('one'));
  expect(view.shown()).toMatchObject({ data: ['two'], refreshing: false });
  await sent[1].answer(['one', 'two']);
  expect(ended.answer).toBeNull();
  expect(view.shown().data).toEqual(['two']);
  expect(load).toHaveBeenCalledTimes(2);
  view.unmount();
  expect((await open()).shown().data).toEqual(['two']);
});

it('changes the kept answer after a failed read too, and leaves the error', async () => {
  const view = await open();
  await sent[0].answer(['one', 'two']);
  await view.refresh();
  await sent[1].refuse(offline);
  await view.replace(without('one'));
  expect(view.shown()).toMatchObject({ data: ['two'], error: offline, failures: 1 });
  expect(load).toHaveBeenCalledTimes(2);
  view.unmount();
  expect((await open()).shown()).toMatchObject({ data: ['two'], error: null });
});

it('shows a change to rows it has not read, but does not keep it for all of them', async () => {
  const view = await open();
  await sent[0].refuse(offline);
  await view.replace(and('new'));
  expect(view.shown()).toMatchObject({ data: ['new'], error: offline, loading: false });
  expect(load).toHaveBeenCalledTimes(1);
  view.unmount();
  expect((await open()).shown()).toMatchObject({ data: null, loading: true });
});

it('does not keep a read sent before a change for the next visit, where nothing current was kept', async () => {
  const view = await open();
  await sent[0].answer(['one', 'two']);
  rows.forget('alice', 'a', 1);
  const ended = await view.refresh();
  await view.replace(without('one'));
  await sent[1].answer(['one', 'two']);
  expect(view.shown().data).toEqual(['two']);
  view.unmount();

  // The read is sent again for whoever waits for it, and that answer is the one kept.
  const next = await open();
  expect(next.shown()).toMatchObject({ data: null, loading: true });
  expect(load).toHaveBeenCalledTimes(3);
  await sent[2].answer(['two', 'three']);
  expect(ended.answer).toBeNull();
  expect(next.shown().data).toEqual(['two', 'three']);
});

it('leaves no other view, nor the read ahead, waiting for the read that a change drops', async () => {
  const ahead = rows.preload('alice', 'a', 1);
  const [one, other] = [await open(), await open()];
  await one.replace(and('new'));
  await sent[0].answer(['one']);
  expect(load).toHaveBeenCalledTimes(2);
  expect(other.shown()).toMatchObject({ data: null, loading: true });
  await sent[1].answer(['one', 'new']);
  expect(one.shown().data).toEqual(['new']);
  expect(other.shown()).toMatchObject({ data: ['one', 'new'], loading: false });
  expect(await ahead).toEqual(['one', 'new']);
});

it('shows nothing of the arguments before, nor an answer to them that comes late', async () => {
  const view = await open('a');
  await sent[0].answer(['a']);
  await view.refresh();
  await view.ask('b');
  expect(view.shown()).toMatchObject({ data: null, loading: true, refreshing: false });
  await sent[1].answer(['late a']);
  expect(view.shown()).toMatchObject({ data: null, loading: true });
  await sent[2].answer(['b']);
  expect(view.shown().data).toEqual(['b']);
});

it('takes a change and a refresh of the arguments before for what they are', async () => {
  const view = await open('a');
  await sent[0].answer(['a']);
  const before = view.shown();
  await view.ask('b');
  await act(async () => {
    before.replace(and('more'));
    void before.refresh();
  });
  expect(load.mock.calls.map(([part]) => part)).toEqual(['a', 'b', 'a']);
  expect(view.shown()).toMatchObject({ data: null, loading: true, refreshing: false });
  await sent[1].answer(['b']);
  expect(view.shown().data).toEqual(['b']);
  await sent[2].refuse(offline);
  expect(view.shown()).toMatchObject({ data: ['b'], error: null });
  await view.ask('a');
  expect(view.shown().data).toEqual(['a', 'more']);
});

it('reads again with the newest arguments, also where the kept answer is the same', async () => {
  const view = await open();
  await sent[0].answer(['one']);
  await view.ask('a', 2);
  expect(load).toHaveBeenCalledTimes(1);
  await view.refresh();
  expect(load).toHaveBeenLastCalledWith('a', 2);
});

it('shows nothing of an account once another has signed in, or none is', async () => {
  const view = await open();
  await sent[0].answer(['of alice']);
  session.account = 'bob';
  await view.ask('a');
  expect(view.shown()).toMatchObject({ data: null, loading: true });
  await sent[1].answer(['of bob']);
  session.account = undefined;
  await view.ask('a');
  expect(view.shown()).toMatchObject({ data: null, loading: true });
});

it('shows an answer without an account, and does not keep it', async () => {
  session.account = undefined;
  const view = await open();
  await sent[0].answer(['one']);
  expect(view.shown().data).toEqual(['one']);
  view.unmount();
  expect((await open()).shown()).toMatchObject({ data: null, loading: true });
});

it('reads only while it is active, and lets no read land that was out when it stopped', async () => {
  const view = renderHook(({ active }) => useRead(rows, ['a', 1], { active }), {
    initialProps: { active: false },
  });
  const turn = async (active: boolean) => {
    view.rerender({ active });
    await act(async () => {});
  };
  expect(load).not.toHaveBeenCalled();
  await turn(true);
  await turn(false);
  await sent[0].answer(['one']);
  expect(view.result.current.data).toBeNull();
  await turn(true);
  await sent[1].answer(['one', 'two']);
  expect(view.result.current.data).toEqual(['one', 'two']);
  expect(load).toHaveBeenCalledTimes(2);
});

it('gives a change its answer, or why there is none, also once the view has gone', async () => {
  for (const [end, expected] of [
    [() => sent.at(-1)!.answer(['two']), { status: 'fulfilled', value: ['two'] }],
    [() => sent.at(-1)!.refuse(offline), { status: 'rejected', reason: offline }],
  ] as const) {
    const view = await open();
    await sent.at(-1)!.answer(['one']);
    let ended: Promise<PromiseSettledResult<string[]>[]>;
    act(() => void (ended = Promise.allSettled([view.shown().refreshOrThrow()])));
    view.unmount();
    await end();
    expect(await ended!).toEqual([expected]);
  }
});
