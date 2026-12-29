// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import { fetchWithAuth } from '@/lib/api/client';
import { deferred } from '@/test/deferred';

import {
  adminChangesSeen,
  adminKept,
  emptyAdminAnswers,
  onAdminChanged,
  useAdminView,
  useAgainAfterChange,
  useBothViews,
} from './adminKept';
import { ADMIN_UNANSWERED_CHANGE_MS } from './adminReads';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin',
}));

type Sent = {
  path: string;
  method: string;
  answer: (body: unknown, status?: number) => void;
  fail: () => void;
};
/** The requests sent, each held until it is answered. */
let sent: Sent[] = [];
beforeEach(() => {
  sent = [];
  vi.stubGlobal('fetch', (input: string, init: RequestInit = {}) => {
    const response = deferred<Response>();
    sent.push({
      path: new URL(input, 'http://app').pathname,
      method: init.method ?? 'GET',
      answer: (body, status = 200) => response.resolve(Response.json(body, { status })),
      fail: () => response.reject(new TypeError('Failed to fetch')),
    });
    return response.promise;
  });
});

const rows = adminKept('test-rows', async (signal, part: string): Promise<string> => {
  const response = await fetchWithAuth(`/admin/agent/test-rows/${part}`, { signal });
  if (!response.ok) throw new Error(`refused ${response.status}`);
  return response.json();
});
const change = () => fetchWithAuth('/admin/agent/runner-hosts/one', { method: 'PATCH' });
const settle = () => new Promise((resolve) => setTimeout(resolve));

/** Reads `part` and has it answered with `body`. */
async function readAs(part: string, body: string) {
  const read = rows.read('admin', part);
  await vi.waitFor(() => expect(sent.at(-1)?.path).toMatch(new RegExp(`/${part}$`)));
  sent.at(-1)!.answer(body);
  expect(await read).toBe(body);
}

describe('the answers kept of the admin pages', () => {
  it('are not shown while a change is being sent, nor after it until they are read again', async () => {
    await readAs('a', 'before');
    expect(rows.last('admin', 'a')).toBe('before');
    const changed = change();
    expect(rows.last('admin', 'a')).toBeNull();
    sent.at(-1)!.answer({});
    await changed;
    await settle();
    expect(rows.last('admin', 'a')).toBeNull();
    await readAs('a', 'after');
    expect(rows.last('admin', 'a')).toBe('after');
  });

  it('are read only once a change under way has been answered, by a page opened meanwhile', async () => {
    const changed = change();
    const read = rows.read('admin', 'a');
    await settle();
    expect(sent.map(({ method }) => method)).toEqual(['PATCH']);
    sent[0].answer({});
    await changed;
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    sent[1].answer('after');
    expect(await read).toBe('after');
  });

  it('take nothing from a read that a change overtook', async () => {
    const read = rows.read('admin', 'a');
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    const changed = change();
    sent[1].answer({});
    await changed;
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    sent[0].answer('from before the change');
    sent[2].answer('after');
    expect(await read).toBe('after');
    expect(rows.last('admin', 'a')).toBe('after');
  });

  it('are read again after a change whose answer was lost, which may still be made', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const changed = change().catch(() => undefined);
      sent[0].fail();
      await changed;
      await readAs('a', 'maybe from before');
      expect(rows.last('admin', 'a')).toBe('maybe from before');
      await vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS);
      expect(rows.last('admin', 'a')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('leave the number of pages a list had, which a refusal takes too', async () => {
    const { result } = renderHook(() => useAdminView(rows, 'a'));
    const left = result.current.left!;
    left.keep({ page: 'two pages', later: 1 });
    left.keepLater(1);
    const changed = change();
    sent.at(-1)!.answer({});
    await changed;
    await settle();
    expect([left.last(), left.later()]).toEqual([null, 1]);
    emptyAdminAnswers();
    expect(left.later()).toBe(0);
  });

  it('count as changed once a refusal has emptied them', () => {
    const seen = adminChangesSeen();
    emptyAdminAnswers();
    expect(adminChangesSeen()).not.toBe(seen);
  });

  it('stay when a request only asks', async () => {
    await readAs('a', 'kept');
    const seen = adminChangesSeen();
    const query = fetchWithAuth('/admin/agent/database/query', { method: 'POST' });
    expect(rows.last('admin', 'a')).toBe('kept');
    sent.at(-1)!.answer({});
    await query;
    await settle();
    expect(rows.last('admin', 'a')).toBe('kept');
    expect(adminChangesSeen()).toBe(seen);
  });

  it.each([401, 403])('are gone once any request is answered with %i', async (status) => {
    await readAs('a', 'kept');
    const refused = fetchWithAuth('/admin/agent/overview');
    sent.at(-1)!.answer({}, status);
    await refused;
    await settle();
    expect(rows.last('admin', 'a')).toBeNull();
  });

  it('take an answer sent before a refusal only after asking whether it is still allowed', async () => {
    const read = rows.read('admin', 'a').catch((cause: Error) => cause.message);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    emptyAdminAnswers();
    sent[0].answer('from while it was allowed');
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    sent[1].answer({}, 403);
    expect(await read).toBe('refused 403');
    expect(rows.last('admin', 'a')).toBeNull();
  });

  it('leave nothing of one session to the next', async () => {
    await readAs('a', 'kept');
    clearAccountResources();
    expect(rows.last('admin', 'a')).toBeNull();
    await readAs('a', 'again');
    expect(rows.last('another-admin', 'a')).toBeNull();
  });

  it('say that they are outdated, until nobody listens', async () => {
    const listener = vi.fn();
    const ignore = onAdminChanged(listener);
    const first = change();
    sent.at(-1)!.answer({});
    await first;
    await settle();
    expect(listener).toHaveBeenCalledTimes(1);
    ignore();
    const second = change();
    sent.at(-1)!.answer({});
    await second;
    await settle();
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe('a view of one selection', () => {
  it('is the same until the selection changes, whatever object holds it', () => {
    const { result, rerender } = renderHook(({ part }) => useAdminView(rows, part), {
      initialProps: { part: 'a' },
    });
    const first = result.current;
    rerender({ part: ['a'].join('') });
    expect(result.current).toBe(first);
    rerender({ part: 'b' });
    expect(result.current).not.toBe(first);
  });

  it('has two answers only when both are kept', async () => {
    const { result } = renderHook(() =>
      useBothViews(useAdminView(rows, 'a'), useAdminView(rows, 'b')),
    );
    await act(() => readAs('a', 'one'));
    expect(result.current.last()).toBeNull();
    await act(() => readAs('b', 'two'));
    expect(result.current.last()).toEqual(['one', 'two']);
  });
});

describe('a view opened while a change is under way', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('reads again once a change that took longer than a read waits has ended', async () => {
    const changed = change();
    const again = vi.fn();
    renderHook(() => useAgainAfterChange(again));
    const read = rows.read('admin', 'a');
    await vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS);
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    sent[1].answer('from before');
    expect(await read).toBe('from before');
    expect(again).not.toHaveBeenCalled();

    sent[0].answer({});
    await changed;
    await vi.waitFor(() => expect(again).toHaveBeenCalledTimes(1));
    await readAs('a', 'after');
  });

  it('reads again at once and once more after a change that was given up on', async () => {
    const changed = change().catch(() => undefined);
    const again = vi.fn();
    renderHook(() => useAgainAfterChange(again));
    sent[0].fail();
    await changed;
    await vi.waitFor(() => expect(again).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS);
    expect(again).toHaveBeenCalledTimes(2);
  });

  it('also when the change was given up on just before', async () => {
    const changed = change().catch(() => undefined);
    sent[0].fail();
    await changed;
    await vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS / 2);
    const again = vi.fn();
    renderHook(() => useAgainAfterChange(again));
    await vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS / 2);
    expect(again).toHaveBeenCalledTimes(1);
  });

  it('leaves the changes that it sends itself, and those after it closed, alone', async () => {
    const again = vi.fn();
    const own = renderHook(() => useAgainAfterChange(again));
    const first = change();
    sent[0].answer({});
    await first;
    await vi.advanceTimersByTimeAsync(0);
    own.unmount();

    const second = change();
    const closed = renderHook(() => useAgainAfterChange(again));
    closed.unmount();
    sent[1].answer({});
    await second;
    await vi.advanceTimersByTimeAsync(0);
    expect(again).not.toHaveBeenCalled();
  });
});
