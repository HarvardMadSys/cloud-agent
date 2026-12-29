// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { keptRead } from '@/lib/query/keptRead';
import { held } from '@/test/heldRequest';
import { useRead } from './useRead';

const session = vi.hoisted(() => ({ account: 'alice' as string | undefined }));
vi.mock('./AuthProvider', () => ({ useSignedInAccount: () => session.account }));

const load = vi.fn<(part: string) => Promise<string[]>>();
const rows = keptRead('use-read-test', (_, part: string) => load(part));

/** Each read, to be answered when the test chooses. */
let sent: ReturnType<typeof held<string[]>>[];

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

async function open(part = 'a', options?: { keepShown?: boolean }) {
  const view = renderHook(({ of }) => useRead(rows, [of], options), { initialProps: { of: part } });
  await act(async () => {});
  return {
    ...view,
    shown: () => view.result.current,
    ask: async (of: string) => {
      view.rerender({ of });
      await act(async () => {});
    },
  };
}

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

it('sends one read for the views open together, and shows both its answer', async () => {
  const views = [await open(), await open()];
  expect(load).toHaveBeenCalledTimes(1);
  await sent[0].answer(['one']);
  expect(views.map((view) => view.shown().data)).toEqual([['one'], ['one']]);
});

it('keeps the answer and the error while it reads again, until a read answers', async () => {
  const view = await open();
  await sent[0].answer(['one']);
  const offline = new Error('offline');
  for (const failures of [1, 2]) {
    let answer: unknown;
    act(
      () =>
        void view
          .shown()
          .refresh()
          .then((found) => (answer = found)),
    );
    await act(async () => {});
    expect(view.shown()).toMatchObject({
      data: ['one'],
      error: failures === 1 ? null : offline,
      refreshing: true,
    });
    await sent[failures].refuse(offline);
    expect(answer).toBeNull();
    expect(view.shown()).toMatchObject({
      data: ['one'],
      error: offline,
      failures,
      loading: false,
      refreshing: false,
    });
  }
  let answer: unknown;
  act(
    () =>
      void view
        .shown()
        .refresh()
        .then((found) => (answer = found)),
  );
  await act(async () => {});
  await sent[3].answer(['two']);
  expect(answer).toEqual(['two']);
  expect(view.shown()).toMatchObject({ data: ['two'], error: null });
});

it('does not show the failure of an earlier visit while it reads', async () => {
  const first = await open();
  await sent[0].refuse(new Error('offline'));
  expect(first.shown()).toMatchObject({ data: null, loading: false, failures: 1 });
  first.unmount();
  const next = await open();
  expect(next.shown()).toMatchObject({ error: null, loading: true, failures: 0 });
  await sent[1].refuse(new Error('still offline'));
  expect(next.shown()).toMatchObject({ error: new Error('still offline'), failures: 1 });
});

it('shows a failure after the cache has let the read go and begun it anew', async () => {
  const first = await open();
  await sent[0].refuse(new Error('offline'));
  first.unmount();
  const next = await open();
  await act(async () => {
    appQueryClient.removeQueries({ queryKey: rows.keyOf('alice', 'a') });
    void rows.read('alice', 'a').catch(() => undefined);
  });
  await sent.at(-1)!.refuse(new Error('still offline'));
  expect(next.shown()).toMatchObject({ error: new Error('still offline'), failures: 1 });
});

it('shows what a change left, not the answer of a read sent before it', async () => {
  const view = await open();
  await sent[0].answer(['one', 'two']);
  act(() => void view.shown().refresh());
  await act(async () => {});
  await act(async () => view.shown().replace((old) => old.filter((row) => row !== 'one')));
  expect(view.shown().data).toEqual(['two']);
  await sent[1].answer(['one', 'two']);
  expect(view.shown().data).toEqual(['two']);
  await act(async () => view.shown().replace(['three']));
  expect(view.shown()).toMatchObject({ data: ['three'], refreshing: false });
});

it('shows a change to rows it could not read again, but not on the next visit', async () => {
  const view = await open();
  await sent[0].answer(['one', 'two']);
  act(() => void view.shown().refresh());
  await act(async () => {});
  await sent[1].refuse(new Error('offline'));
  await act(async () => view.shown().replace((old) => old.filter((row) => row !== 'one')));
  expect(view.shown()).toMatchObject({ data: ['two'], error: new Error('offline') });

  // A read sent before a change does not bring the row back.
  act(() => void view.shown().refresh());
  await act(async () => {});
  await act(async () => view.shown().replace((old) => [...old, 'three']));
  await sent[2].answer(['one', 'two']);
  expect(view.shown().data).toEqual(['two', 'three']);
  view.unmount();
  expect((await open()).shown()).toMatchObject({ data: null, loading: true });
});

it('reads again after a change to rows it has not read', async () => {
  const view = await open();
  await sent[0].refuse(new Error('offline'));
  await act(async () => view.shown().replace((old) => [...old, 'new']));
  expect(view.shown()).toMatchObject({ data: null, error: new Error('offline') });
  await sent[1].answer(['one', 'new']);
  expect(view.shown()).toMatchObject({ data: ['one', 'new'], error: null });
});

it('keeps the answer to the arguments before only where it is asked to', async () => {
  const plain = await open('a');
  const keeping = await open('a', { keepShown: true });
  await sent[0].answer(['a']);
  await plain.ask('b');
  await keeping.ask('b');
  expect(plain.shown()).toMatchObject({ data: null, loading: true });
  expect(keeping.shown()).toMatchObject({ data: ['a'], loading: true });

  // Once these have failed, nothing on screen says it is the answer to others.
  await sent[1].refuse(new Error('offline'));
  expect(keeping.shown()).toMatchObject({ data: null, loading: false });
  await keeping.ask('c');
  expect(keeping.shown()).toMatchObject({ data: null, error: null, loading: true });
});

it('shows nothing of an account once another has signed in', async () => {
  const view = await open('a', { keepShown: true });
  await sent[0].answer(['of alice']);
  session.account = 'bob';
  await view.ask('b');
  expect(view.shown()).toMatchObject({ data: null, loading: true });
  await view.ask('a');
  expect(view.shown()).toMatchObject({ data: null, loading: true });
});

it('shows nothing once the session has ended', async () => {
  const view = await open('a', { keepShown: true });
  await sent[0].answer(['of alice']);
  act(() => clearAccountResources());
  expect(view.shown()).toMatchObject({ data: null });
});

it('keeps an answer as long as its view without an account', async () => {
  session.account = undefined;
  const view = await open();
  await sent[0].answer(['one']);
  expect(view.shown().data).toEqual(['one']);
  view.unmount();
  const next = await open();
  expect(next.shown()).toMatchObject({ data: null, loading: true });
});
