// @vitest-environment jsdom

import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';

import { emptyAdminAnswers, type AdminView, type LeftPages } from './adminKept';
import { changeUnderWay } from './changeUnderWay';
import { useCursorPages } from './useCursorPages';

interface Page {
  rows: string[];
  next_cursor: string | null;
}

type First = () => Promise<Page>;

/** The first page as `first` answers it; `kept` is from the last visit. */
function viewOf(first: First, kept: Page | null = null): AdminView<Page> {
  return { last: () => kept, read: first, reread: first, keep: () => {} };
}

function rejectsOnAbort(signal: AbortSignal): Promise<Page> {
  return new Promise((_resolve, reject) =>
    signal.addEventListener('abort', () =>
      reject(new DOMException('This operation was aborted', 'AbortError')),
    ),
  );
}

function page(rows: string[], next_cursor: string | null = null): Page {
  return { rows, next_cursor };
}

function mount(first: First, unreadable?: string, kept: Page | null = null) {
  const next = vi.fn<(cursor: string, last: Page, signal: AbortSignal) => Promise<Page>>();
  const onDenied = vi.fn();
  const onReading = vi.fn();
  const hook = renderHook(
    ({ view }: { view: AdminView<Page> }) =>
      useCursorPages({
        name: 'letters',
        first: view,
        unreadable,
        next,
        merge: (previous, more) => ({ ...more, rows: [...previous.rows, ...more.rows] }),
        onDenied,
        onReading,
      }),
    { initialProps: { view: viewOf(first, kept) } },
  );
  /** Another selection, whose first page `first` answers. */
  const select = (other: First) => hook.rerender({ view: viewOf(other) });
  return { ...hook, select, next, onDenied, onReading };
}

async function mountWithPage(first: Page) {
  const mounted = mount(vi.fn().mockResolvedValue(first));
  await waitFor(() => expect(mounted.result.current.page).toEqual(first));
  return mounted;
}

afterEach(cleanup);

describe('useCursorPages', () => {
  it('reads the first page and says while it loads', async () => {
    const first = vi.fn().mockResolvedValue(page(['a'], 'c1'));
    const { result, onReading } = mount(first);

    expect(result.current).toMatchObject({
      page: null,
      loading: true,
      moreLoading: false,
      error: null,
    });
    expect(first).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.page).toEqual(page(['a'], 'c1'));
    expect(onReading.mock.calls).toEqual([[true], [false]]);
  });

  it('renders the rows once, with the parent that keeps whether they load', async () => {
    const first = viewOf(vi.fn().mockResolvedValue(page(['a'])));
    const next = vi.fn();
    const onDenied = vi.fn();
    const rendered: { rows: boolean; parentLoading: boolean }[] = [];
    renderHook(() => {
      const [parentLoading, onReading] = useState(true);
      const { page: read } = useCursorPages<Page>({
        first,
        next,
        merge: (_, more) => more,
        onDenied,
        onReading,
      });
      rendered.push({ rows: read !== null, parentLoading });
    });
    await waitFor(() => expect(rendered.at(-1)).toEqual({ rows: true, parentLoading: false }));
    expect(rendered.filter(({ rows }) => rows)).toHaveLength(1);
  });

  it("appends the next page, read from the last page's cursor", async () => {
    const { result, next, onReading } = await mountWithPage(page(['a'], 'c1'));
    const more = deferred<Page>();
    next.mockReturnValueOnce(more.promise);

    act(() => void result.current.loadMore());
    expect(result.current.moreLoading).toBe(true);
    expect(next).toHaveBeenCalledExactlyOnceWith('c1', page(['a'], 'c1'), expect.any(AbortSignal));
    act(() => void result.current.loadMore());
    expect(next).toHaveBeenCalledTimes(1);

    await act(async () => more.resolve(page(['b'])));
    expect(result.current.page).toEqual(page(['a', 'b']));
    expect(result.current.moreLoading).toBe(false);
    await act(() => result.current.loadMore());
    expect(next).toHaveBeenCalledTimes(1);
    expect(onReading.mock.calls).toEqual([[true], [false]]);
  });

  it('shows why the first page failed and reads it again on reload', async () => {
    const first = vi
      .fn()
      .mockRejectedValueOnce(new Error('Try again'))
      .mockResolvedValueOnce(page(['a']));
    const { result } = mount(first);
    await waitFor(() => expect(result.current.error).toBe('Try again'));
    expect(result.current).toMatchObject({ page: null, loading: false });

    act(() => result.current.reload());
    expect(result.current).toMatchObject({ error: null, loading: true });
    await waitFor(() => expect(result.current.page).toEqual(page(['a'])));
    expect(first).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBeNull();
  });

  it('keeps the rows on screen when a later page fails, and clears the error on the next try', async () => {
    const { result, next } = await mountWithPage(page(['a'], 'c1'));
    next.mockRejectedValueOnce(new Error('Try again'));

    await act(() => result.current.loadMore());
    expect(result.current).toMatchObject({
      page: page(['a'], 'c1'),
      error: null,
      stale: false,
      moreError: 'Try again',
      moreLoading: false,
      loading: false,
    });

    const more = deferred<Page>();
    next.mockReturnValueOnce(more.promise);
    act(() => void result.current.loadMore());
    expect(result.current.moreError).toBeNull();
    await act(async () => more.resolve(page(['b'])));
    expect(result.current.page).toEqual(page(['a', 'b']));
  });

  it('reads every page on screen again on a retry, and the first alone on a reload', async () => {
    const first = vi.fn<First>().mockResolvedValueOnce(page(['a'], 'c1'));
    const { result, next } = mount(first);
    await waitFor(() => expect(result.current.page).not.toBeNull());
    next.mockResolvedValueOnce(page(['b'], 'c2'));
    await act(() => result.current.loadMore());
    first.mockRejectedValueOnce(new Error('Try again'));
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.error).toBe('Try again'));
    expect(result.current).toMatchObject({ page: page(['a', 'b'], 'c2'), stale: true });

    first.mockResolvedValueOnce(page(['A'], 'C1'));
    next.mockResolvedValueOnce(page(['B'], 'C2'));
    act(() => result.current.retry?.());
    await waitFor(() => expect(result.current.page).toEqual(page(['A', 'B'], 'C2')));
    expect(result.current).toMatchObject({ error: null, stale: false });

    first.mockResolvedValueOnce(page(['1'], 'c1'));
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.page).toEqual(page(['1'], 'c1')));
  });

  it('counts the pages of another selection from its own first page', async () => {
    const { result, next, select } = await mountWithPage(page(['a'], 'c1'));
    next.mockResolvedValueOnce(page(['b'], 'c2')).mockResolvedValueOnce(page(['c'], 'c3'));
    await act(() => result.current.loadMore());
    await act(() => result.current.loadMore());
    next.mockClear();

    const other = vi.fn<First>().mockRejectedValueOnce(new Error('Database unavailable'));
    select(other.mockResolvedValue(page(['x'], 'd1')));
    await waitFor(() => expect(result.current.error).toBe('Database unavailable'));
    act(() => result.current.retry!());
    await waitFor(() => expect(result.current.page).toEqual(page(['x'], 'd1')));
    expect(result.current.error).toBeNull();
    expect(next).not.toHaveBeenCalled();
  });

  it('lets a later page arrive before a retry reads the rows again', async () => {
    const first = vi.fn<First>().mockRejectedValue(new Error('Database unavailable'));
    const { result, next } = mount(first, undefined, page(['a'], 'c1'));
    await waitFor(() => expect(result.current.stale).toBe(true));
    const later = deferred<Page>();
    next.mockReturnValueOnce(later.promise).mockResolvedValue(page(['B']));
    act(() => void result.current.loadMore());
    first.mockResolvedValue(page(['A'], 'C1'));
    act(() => result.current.retry!());
    expect(next.mock.calls[0][2].aborted).toBe(false);
    await act(async () => later.resolve(page(['b'])));
    await waitFor(() => expect(result.current.page).toEqual(page(['A', 'B'])));
    expect(result.current.moreLoading).toBe(false);
  });

  it('hands a refused first page to onDenied instead of an error', async () => {
    const { result, onDenied } = mount(
      vi.fn().mockRejectedValue(new APIError('FORBIDDEN', 'Denied', 403)),
    );

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(onDenied).toHaveBeenCalledTimes(1);
    expect(result.current).toMatchObject({ page: null, error: null });
  });

  it('hands a refused later page to onDenied instead of an error', async () => {
    const { result, next, onDenied } = await mountWithPage(page(['a'], 'c1'));
    next.mockRejectedValueOnce(new APIError('UNAUTHORIZED', 'Signed out', 401));

    await act(() => result.current.loadMore());
    expect(onDenied).toHaveBeenCalledTimes(1);
    expect(result.current).toMatchObject({ error: null, moreLoading: false });
  });

  describe('read behind what is on screen', () => {
    const { signal } = new AbortController();

    it('takes every page again, and says nothing of reading', async () => {
      const { result, next, onReading } = await mountWithPage(page(['a'], 'c1'));
      next.mockResolvedValueOnce(page(['b'], 'c2'));
      await act(() => result.current.loadMore());
      onReading.mockClear();
      const more = deferred<Page>();
      next.mockReturnValueOnce(more.promise);
      let read!: Promise<Page | null>;
      await act(async () => void (read = result.current.readBehind(signal)));
      expect(result.current).toMatchObject({ page: page(['a', 'b'], 'c2'), reading: false });
      await act(async () => more.resolve(page(['B'], 'c2')));
      expect(await read).toEqual(page(['a', 'B'], 'c2'));
      expect(result.current).toMatchObject({ page: page(['a', 'B'], 'c2'), later: 1 });
      expect(onReading).not.toHaveBeenCalled();
    });

    it('gives way to a later page asked for meanwhile, and to other filters', async () => {
      const slow = deferred<Page>();
      const first = vi.fn().mockResolvedValueOnce(page(['a'], 'c1'));
      const { result, next, select } = mount(first.mockReturnValue(slow.promise));
      await waitFor(() => expect(result.current.page).toEqual(page(['a'], 'c1')));
      let read!: Promise<Page | null>;
      await act(async () => void (read = result.current.readBehind(signal)));
      next.mockResolvedValueOnce(page(['b'], 'c2'));
      await act(() => result.current.loadMore());
      await act(async () => slow.resolve(page(['A'], 'c1')));
      expect(await read).toBeNull();
      expect(result.current.page).toEqual(page(['a', 'b'], 'c2'));

      const slower = deferred<Page>();
      first.mockReturnValue(slower.promise);
      await act(async () => void (read = result.current.readBehind(signal)));
      select(async () => page(['x']));
      await waitFor(() => expect(result.current.page).toEqual(page(['x'])));
      await act(async () => slower.resolve(page(['old'])));
      expect(await read).toBeNull();
      expect(result.current.page).toEqual(page(['x']));
    });

    it('sends nothing while another read is under way', async () => {
      const slow = deferred<Page>();
      const first = vi
        .fn()
        .mockResolvedValueOnce(page(['a']))
        .mockReturnValue(slow.promise);
      const { result } = mount(first);
      await waitFor(() => expect(result.current.page).toEqual(page(['a'])));
      act(() => result.current.reload());
      expect(await result.current.readBehind(signal)).toBeNull();
      expect(first).toHaveBeenCalledTimes(2);
    });

    it('hands a refusal to onDenied', async () => {
      const first = vi.fn().mockResolvedValueOnce(page(['a']));
      const { result, onDenied } = mount(
        first.mockRejectedValue(new APIError('INVALID_TOKEN', 'no', 403)),
      );
      await waitFor(() => expect(result.current.page).toEqual(page(['a'])));
      await act(async () => void (await result.current.readBehind(signal)));
      expect(onDenied).toHaveBeenCalledTimes(1);
      expect(result.current.page).toBeNull();
    });
  });

  it('starts over when the first read changes and ignores the old response', async () => {
    const stale = deferred<Page>();
    const firstA = vi.fn().mockReturnValue(stale.promise);
    const firstB = vi.fn().mockResolvedValue(page(['b']));
    const { result, select } = mount(firstA);

    select(firstB);
    expect(firstA).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(result.current.page).toEqual(page(['b'])));

    await act(async () => stale.resolve(page(['stale'])));
    expect(result.current.page).toEqual(page(['b']));
    expect(result.current.loading).toBe(false);
  });

  it('abandons a later page in flight when it starts over', async () => {
    const { result, next, select } = await mountWithPage(page(['a'], 'c1'));
    const more = deferred<Page>();
    next.mockReturnValueOnce(more.promise);
    act(() => void result.current.loadMore());

    const restarted = deferred<Page>();
    select(vi.fn().mockReturnValue(restarted.promise));
    expect(next.mock.calls[0][2].aborted).toBe(true);
    expect(result.current).toMatchObject({ page: null, loading: true, moreLoading: false });

    await act(async () => more.resolve(page(['stale'])));
    expect(result.current.page).toBeNull();
    await act(async () => restarted.resolve(page(['b'])));
    expect(result.current.page).toEqual(page(['b']));
  });

  it('neither shows nor stops loading for an abandoned first page that fails', async () => {
    const abandoned = deferred<Page>();
    const restarted = deferred<Page>();
    const { result, select } = mount(vi.fn().mockReturnValue(abandoned.promise));

    select(vi.fn().mockReturnValue(restarted.promise));
    await act(async () => abandoned.reject(new Error('Too late')));
    expect(result.current).toMatchObject({ page: null, error: null, loading: true });

    await act(async () => restarted.resolve(page(['b'])));
    expect(result.current).toMatchObject({ page: page(['b']), error: null, loading: false });
  });

  it('shows no error for an abandoned later page that fails on abort', async () => {
    const { result, next, select } = await mountWithPage(page(['a'], 'c1'));
    next.mockImplementationOnce((_cursor, _last, signal) => rejectsOnAbort(signal));
    act(() => void result.current.loadMore());

    select(vi.fn().mockReturnValue(deferred<Page>().promise));
    await act(async () => {});
    expect(result.current).toMatchObject({
      page: null,
      error: null,
      loading: true,
      moreLoading: false,
    });
  });

  it('keeps loading the current later page when an abandoned one settles', async () => {
    const { result, next, select } = await mountWithPage(page(['a'], 'c1'));
    const abandoned = deferred<Page>();
    next.mockReturnValueOnce(abandoned.promise);
    act(() => void result.current.loadMore());
    select(vi.fn().mockResolvedValue(page(['b'], 'c2')));
    await waitFor(() => expect(result.current.page).toEqual(page(['b'], 'c2')));
    next.mockReturnValueOnce(deferred<Page>().promise);
    act(() => void result.current.loadMore());

    await act(async () => abandoned.resolve(page(['stale'])));
    expect(result.current).toMatchObject({ page: page(['b'], 'c2'), moreLoading: true });
  });

  it('shows the page kept from before while it reads that again', async () => {
    const again = deferred<Page>();
    const { result } = mount(() => again.promise, undefined, page(['kept'], 'c1'));
    expect(result.current).toMatchObject({
      page: page(['kept'], 'c1'),
      loading: false,
      reading: true,
    });
    await act(async () => again.resolve(page(['new'])));
    expect(result.current).toMatchObject({ page: page(['new']), reading: false });
  });

  it('says that the rows kept from before are old when reading them again fails', async () => {
    const { result } = mount(
      () => Promise.reject(new Error('Try again')),
      undefined,
      page(['kept'], 'c1'),
    );
    await waitFor(() => expect(result.current.reading).toBe(false));
    expect(result.current).toMatchObject({
      page: page(['kept'], 'c1'),
      error: 'Try again',
      stale: true,
    });
  });

  it('reads a later page after the first page under way, and loses neither', async () => {
    const again = deferred<Page>();
    const { result, next } = mount(() => again.promise, undefined, page(['kept'], 'old'));
    next.mockResolvedValueOnce(page(['more']));
    act(() => void result.current.loadMore());
    expect(result.current.moreLoading).toBe(true);
    // The old cursor continues rows that the new first page is about to replace.
    expect(next).not.toHaveBeenCalled();
    await act(async () => again.resolve(page(['new'], 'c1')));
    await waitFor(() => expect(result.current.page).toEqual(page(['new', 'more'])));
    expect(next).toHaveBeenCalledExactlyOnceWith('c1', page(['new'], 'c1'), expect.anything());
    expect(result.current.moreLoading).toBe(false);
  });

  it('abandons a later page in flight when unmounted', async () => {
    const { result, next, unmount } = await mountWithPage(page(['a'], 'c1'));
    next.mockReturnValueOnce(deferred<Page>().promise);
    act(() => void result.current.loadMore());

    unmount();
    expect(next.mock.calls[0][2].aborted).toBe(true);
  });

  it('shows why the rows cannot be read and reads nothing', async () => {
    const first = vi.fn();
    const { result, next, onReading } = mount(first, 'This link is missing one end of its window.');
    const unread = {
      page: null,
      loading: false,
      error: 'This link is missing one end of its window.',
    };

    expect(result.current).toMatchObject(unread);
    expect(result.current.retry).toBeUndefined();
    act(() => result.current.reload());
    await act(() => result.current.loadMore());
    expect(result.current).toMatchObject(unread);
    expect(first).not.toHaveBeenCalled();
    expect(next).not.toHaveBeenCalled();
    expect(onReading.mock.calls).toEqual([[false]]);
  });

  it('reads every page on screen again once a change under way when it opened has ended', async () => {
    const end = changeUnderWay();
    const first = vi.fn<First>().mockResolvedValueOnce(page(['a'], 'c1'));
    const { result, next } = mount(first);
    await waitFor(() => expect(result.current.page).not.toBeNull());
    next.mockResolvedValueOnce(page(['b'], 'c2'));
    await act(() => result.current.loadMore());
    expect(result.current.page).toEqual(page(['a', 'b'], 'c2'));

    first.mockResolvedValueOnce(page(['A'], 'C1'));
    const more = deferred<Page>();
    next.mockReturnValueOnce(more.promise);
    await act(async () => end());
    await waitFor(() => expect(next).toHaveBeenCalledTimes(2));
    expect(next).toHaveBeenLastCalledWith('C1', page(['A'], 'C1'), expect.anything());
    // Neither page goes while they are read.
    expect(result.current.page).toEqual(page(['a', 'b'], 'c2'));
    await act(async () => more.resolve(page(['B'], 'C2')));
    expect(result.current.page).toEqual(page(['A', 'B'], 'C2'));
  });

  it('keeps the rows of every page when a later one cannot be read again after a change', async () => {
    const end = changeUnderWay();
    const first = vi.fn<First>().mockResolvedValueOnce(page(['a'], 'c1'));
    const { result, next } = mount(first);
    await waitFor(() => expect(result.current.page).not.toBeNull());
    next.mockResolvedValueOnce(page(['b'], 'c2'));
    await act(() => result.current.loadMore());

    first.mockResolvedValueOnce(page(['A'], 'C1'));
    next.mockRejectedValueOnce(new Error('Out of reach'));
    await act(async () => end());
    await waitFor(() => expect(result.current.error).toBe('Out of reach'));
    expect(result.current).toMatchObject({
      page: page(['a', 'b'], 'c2'),
      later: 1,
      stale: true,
      moreError: null,
    });
    // Another try reads both again.
    first.mockResolvedValueOnce(page(['A'], 'C1'));
    next.mockResolvedValueOnce(page(['B'], 'C2'));
    await act(async () => result.current.retry?.());
    await waitFor(() => expect(result.current.page).toEqual(page(['A', 'B'], 'C2')));
  });

  it('lets a later page arrive before it reads again after a change', async () => {
    const end = changeUnderWay();
    const first = vi.fn<First>().mockResolvedValueOnce(page(['a'], 'c1'));
    const { result, next } = mount(first);
    await waitFor(() => expect(result.current.page).not.toBeNull());
    const more = deferred<Page>();
    next.mockReturnValueOnce(more.promise);
    act(() => void result.current.loadMore());
    await waitFor(() => expect(next).toHaveBeenCalledTimes(1));

    await act(async () => end());
    expect(first).toHaveBeenCalledTimes(1);
    first.mockResolvedValueOnce(page(['A'], 'C1'));
    next.mockResolvedValueOnce(page(['B']));
    await act(async () => more.resolve(page(['b'])));
    await waitFor(() => expect(result.current.page).toEqual(page(['A', 'B'])));
  });

  it('still says that the rows are old when a later page cannot be read either', async () => {
    const { result, next } = mount(
      () => Promise.reject(new Error('Try again')),
      undefined,
      page(['kept'], 'c1'),
    );
    await waitFor(() => expect(result.current.reading).toBe(false));
    next.mockRejectedValueOnce(new Error('Still out of reach'));
    await act(() => result.current.loadMore());
    expect(result.current).toMatchObject({
      error: 'Try again',
      stale: true,
      moreError: 'Still out of reach',
    });
  });

  describe('left with later pages', () => {
    /** The same selection each time, with what the last visit left. */
    function visits() {
      const onDenied = () => {};
      let kept: LeftPages<Page> | null = null;
      const first = vi.fn<First>().mockResolvedValue(page(['a'], 'c1'));
      const next = vi.fn(async (cursor: string) =>
        cursor === 'c1' ? page(['b'], 'c2') : page(['c']),
      );
      const visit = () => {
        const view: AdminView<Page> = {
          ...viewOf(first, page(['a'], 'c1')),
          left: {
            last: () => kept,
            keep: (pages) => void (kept = pages),
            forget: () => void (kept = null),
          },
        };
        return renderHook(() =>
          useCursorPages({
            name: 'letters',
            first: view,
            next,
            merge: (previous, more) => ({ ...more, rows: [...previous.rows, ...more.rows] }),
            onDenied,
          }),
        );
      };
      /** Leaves with a later page on screen, and a change makes what is kept outdated. */
      const leaveAndChange = async () => {
        const one = visit();
        await waitFor(() => expect(one.result.current.reading).toBe(false));
        await act(() => one.result.current.loadMore());
        one.unmount();
        kept = null;
      };
      return { visit, first, next, kept: () => kept, leaveAndChange };
    }

    it('opens with all of them again, also when it was left before they were read again', async () => {
      const { visit, first, next } = visits();
      const one = visit();
      await waitFor(() => expect(one.result.current.reading).toBe(false));
      await act(() => one.result.current.loadMore());
      one.unmount();

      visit().unmount();
      first.mockResolvedValueOnce(page(['new', 'a'], 'c1'));
      const two = visit();
      expect(two.result.current.page).toEqual(page(['a', 'b'], 'c2'));
      await act(() => two.result.current.loadMore());
      // The rows on screen were read again, and then the page after them.
      expect(two.result.current.page).toEqual(page(['new', 'a', 'b', 'c']));
      expect(next.mock.calls.slice(-2).map(([cursor]) => cursor)).toEqual(['c1', 'c2']);
    });

    it('opens with the first alone after a reload, or once access was refused', async () => {
      const { visit, kept } = visits();
      const one = visit();
      await waitFor(() => expect(one.result.current.reading).toBe(false));
      await act(() => one.result.current.loadMore());
      act(() => one.result.current.reload());
      await waitFor(() => expect(one.result.current.page).toEqual(page(['a'], 'c1')));
      one.unmount();
      expect(kept()).toBeNull();

      const two = visit();
      await waitFor(() => expect(two.result.current.reading).toBe(false));
      await act(() => two.result.current.loadMore());
      act(() => emptyAdminAnswers());
      two.unmount();
      expect(kept()).toBeNull();
    });

    describe('and changed since', () => {
      /** As on Back to a row that was opened from a list with `later` pages after the first. */
      const back = (later = 1, list = 'letters') =>
        window.history.replaceState({ openedRow: { list, key: 'b', later } }, '');
      afterEach(() => {
        window.history.replaceState(null, '');
        vi.useRealTimers();
      });

      it('shows nothing on the way back until as many pages are read again', async () => {
        const { visit, next, leaveAndChange } = visits();
        await leaveAndChange();
        back();
        const held = deferred<Page>();
        next.mockReturnValueOnce(held.promise);
        const two = visit();
        await waitFor(() => expect(next).toHaveBeenCalledTimes(2));
        expect(two.result.current).toMatchObject({ page: null, loading: true });
        await act(() => Promise.resolve(held.resolve(page(['b'], 'c2'))));
        expect(two.result.current).toMatchObject({ page: page(['a', 'b'], 'c2'), loading: false });
        // The next one is the page after those.
        await act(() => two.result.current.loadMore());
        expect(two.result.current.page).toEqual(page(['a', 'b', 'c']));
      });

      it('shows the first page alone on another visit, or on the way to another list', async () => {
        const { visit, next, leaveAndChange } = visits();
        await leaveAndChange();
        for (const come of [() => {}, () => back(1, 'numbers')]) {
          come();
          const two = visit();
          await waitFor(() => expect(two.result.current.reading).toBe(false));
          expect(two.result.current).toMatchObject({ page: page(['a'], 'c1'), later: 0 });
          two.unmount();
        }
        expect(next).toHaveBeenCalledOnce();
      });

      it('reads the first page alone of other filters chosen after the return', async () => {
        back();
        const first = vi.fn<First>().mockRejectedValueOnce(new Error('Out of reach'));
        const { result, select, next } = mount(first);
        await waitFor(() => expect(result.current.error).toBe('Out of reach'));
        select(() => Promise.resolve(page(['x'], 'x1')));
        await waitFor(() => expect(result.current.page).toEqual(page(['x'], 'x1')));
        expect(next).not.toHaveBeenCalled();
      });

      it('shows what is read so far once the others take too long, and each as it comes', async () => {
        const { visit, next, leaveAndChange } = visits();
        await leaveAndChange();
        back(3);
        const answers = [deferred<Page>(), deferred<Page>(), deferred<Page>()];
        answers.forEach(({ promise }) => next.mockReturnValueOnce(promise));
        vi.useFakeTimers();
        const { result } = visit();
        await act(() => vi.advanceTimersByTimeAsync(900));
        expect(result.current).toMatchObject({ page: null, loading: true });
        await act(() => vi.advanceTimersByTimeAsync(200));
        const waiting = { loading: false, reading: true, moreLoading: true };
        expect(result.current).toMatchObject({ ...waiting, page: page(['a'], 'c1'), later: 0 });
        // The page it reads already is not asked for twice.
        await act(() => result.current.loadMore());
        await act(async () => answers[0].resolve(page(['b'], 'c2')));
        expect(result.current).toMatchObject({ ...waiting, page: page(['a', 'b'], 'c2') });
        await act(async () => answers[1].reject(new Error('Out of reach')));
        expect(result.current).toMatchObject({
          page: page(['a', 'b'], 'c2'),
          later: 1,
          moreLoading: false,
          reading: false,
          error: null,
          moreError: 'Out of reach',
        });
      });

      it('shows a first page that took longer than that as it comes', async () => {
        const { visit, first, next, leaveAndChange } = visits();
        await leaveAndChange();
        back();
        const [slow, more] = [deferred<Page>(), deferred<Page>()];
        first.mockReturnValueOnce(slow.promise);
        next.mockReturnValueOnce(more.promise);
        vi.useFakeTimers();
        const { result } = visit();
        await act(() => vi.advanceTimersByTimeAsync(5_000));
        expect(result.current).toMatchObject({ page: null, loading: true });
        await act(async () => slow.resolve(page(['a'], 'c1')));
        expect(result.current).toMatchObject({ page: page(['a'], 'c1'), moreLoading: true });
        await act(async () => more.resolve(page(['b'], 'c2')));
        expect(result.current).toMatchObject({
          page: page(['a', 'b'], 'c2'),
          moreLoading: false,
          reading: false,
        });
      });

      it('reads ten later pages at most, and the next on demand', async () => {
        const { visit, next, leaveAndChange } = visits();
        await leaveAndChange();
        next.mockClear();
        next.mockImplementation(async (cursor: string) => page([cursor], `${cursor}+`));
        back(40);
        const { result } = visit();
        await waitFor(() => expect(result.current.reading).toBe(false));
        expect(next).toHaveBeenCalledTimes(10);
        expect(result.current).toMatchObject({ later: 10, hasMore: true, moreLoading: false });
      });

      it('shows what could be read again, and why the rest could not', async () => {
        const { visit, next, leaveAndChange } = visits();
        await leaveAndChange();
        back();
        next.mockRejectedValueOnce(new Error('Out of reach'));
        const two = visit();
        await waitFor(() => expect(two.result.current.reading).toBe(false));
        expect(two.result.current).toMatchObject({
          page: page(['a'], 'c1'),
          error: null,
          moreError: 'Out of reach',
        });
        await act(() => two.result.current.loadMore());
        expect(two.result.current).toMatchObject({
          page: page(['a', 'b'], 'c2'),
          moreError: null,
        });
      });
    });
  });
});
