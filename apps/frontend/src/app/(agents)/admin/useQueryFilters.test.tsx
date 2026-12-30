// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { followAddressBar, search } from './searchParamsTestFixtures';
import { useQueryFilters } from './useQueryFilters';

vi.mock('next/navigation', async () =>
  (await import('./searchParamsTestFixtures')).navigationMock(),
);

interface Filters {
  q: string;
  error: string | null;
}

/** `q` is the one filter, `all` when none is chosen; any other parameter breaks the link. */
const read = (query: string): Filters => {
  const params = new URLSearchParams(query);
  const unknown = [...params.keys()].find((key) => key !== 'q');
  return { q: params.get('q') || 'all', error: unknown ? `Unsupported filter: ${unknown}` : null };
};
const write = ({ q, error }: Filters) =>
  error ? null : q === 'all' ? '' : new URLSearchParams({ q }).toString();

/** Opens the page at a query, and goes to another as a link, Back or Forward does. */
function open(query: string) {
  goTo(query);
  const page = renderHook(() => useQueryFilters(read, write));
  return {
    filters: () => page.result.current[0],
    choose: (q: string) => act(() => page.result.current[1]({ q, error: null })),
    page,
  };
}
const goTo = (query: string) =>
  act(() => window.history.replaceState(null, '', query ? `/admin/list?${query}` : '/admin/list'));

beforeEach(followAddressBar);
afterEach(() => vi.restoreAllMocks());

it('reads the address, and writes what is chosen back to it in place', () => {
  const { filters, choose } = open('q=one');
  expect(filters().q).toBe('one');
  const entries = window.history.length;
  choose('two');
  expect(filters().q).toBe('two');
  expect(window.location.pathname + window.location.search).toBe('/admin/list?q=two');
  choose('all');
  expect(window.location.pathname + window.location.search).toBe('/admin/list');
  expect(window.history.length).toBe(entries);
});

it('forgets the row to return to at the choice of other filters, before they are drawn', () => {
  goTo('q=one');
  const onEntry = () => window.history.state?.openedRow ?? null;
  const drawn: [string, unknown][] = [];
  window.history.replaceState({ openedRow: { key: 'a' } }, '');
  const page = renderHook(() => {
    const [filters, choose] = useQueryFilters(read, write);
    drawn.push([filters.q, onEntry()]);
    return choose;
  });
  expect(drawn).toEqual([['one', { key: 'a' }]]);
  act(() => page.result.current({ q: 'two', error: null }));
  expect(drawn.at(-1)).toEqual(['two', null]);
  expect(drawn).not.toContainEqual(['two', { key: 'a' }]);
});

it('starts a change from the filters now, not from those on screen', () => {
  const { filters, page } = open('q=a');
  act(() => {
    page.result.current[1]((current) => ({ ...current, q: `${current.q}b` }));
    page.result.current[1]((current) => ({ ...current, q: `${current.q}c` }));
  });
  expect(filters().q).toBe('abc');
  expect(window.location.search).toBe('?q=abc');
});

it('follows Back and Forward, and an address it wrote itself is not read again', () => {
  const { filters, choose } = open('');
  choose('one');
  const written = filters();
  act(() => search.set('q=one'));
  expect(filters()).toBe(written);
  goTo('');
  expect(filters().q).toBe('all');
  goTo('q=one');
  expect(filters().q).toBe('one');
});

it('leaves a link it cannot read in the address, with Back and Forward past it', () => {
  const { filters, choose } = open('q=one');
  goTo('host=x');
  expect(filters().error).toBe('Unsupported filter: host');
  expect(window.location.search).toBe('?host=x');
  goTo('q=one');
  expect(filters()).toEqual({ q: 'one', error: null });
  goTo('host=x');
  expect(filters().error).toBe('Unsupported filter: host');
  expect(window.location.search).toBe('?host=x');
  choose('two');
  expect(filters()).toEqual({ q: 'two', error: null });
  expect(window.location.search).toBe('?q=two');
});

it('names in the address what a query leaves out or no page offers', () => {
  open('q=');
  expect(window.location.pathname + window.location.search).toBe('/admin/list');
});

describe('with a drawer', () => {
  interface List extends Filters {
    entry: string | null;
  }
  const readList = (query: string): List => {
    const params = new URLSearchParams(query);
    return { q: params.get('q') || 'all', error: null, entry: params.get('entry') };
  };
  const writeList = ({ q, entry }: List) =>
    new URLSearchParams({ ...(q === 'all' ? {} : { q }), ...(entry ? { entry } : {}) }).toString();
  const drawerOf = ({ entry }: List) => entry;

  function openList(query: string) {
    goTo('q=before');
    act(() => window.history.pushState(null, '', query ? `/admin/list?${query}` : '/admin/list'));
    const page = renderHook(() => useQueryFilters(readList, writeList, drawerOf));
    return {
      list: () => page.result.current[0],
      rerender: () => page.rerender(),
      set: (next: Partial<List>) =>
        act(() => page.result.current[1]((current) => ({ ...current, ...next }))),
    };
  }
  /** The browser's own Back and Forward, which tell the page later. */
  const travel = (go: () => void) =>
    act(async () => {
      const arrived = new Promise((resolve) =>
        window.addEventListener('popstate', resolve, { once: true }),
      );
      go();
      await arrived;
    });
  const popped = () => travel(() => undefined);

  it('adds one entry for the drawer, which Back closes, however many it has shown', async () => {
    const { list, set } = openList('q=one');
    const entries = window.history.length;
    set({ entry: '7' });
    set({ entry: '6' });
    set({ entry: '5' });
    expect(window.location.search).toBe('?q=one&entry=5');
    expect(window.history.length).toBe(entries + 1);
    await travel(() => window.history.back());
    expect(window.location.search).toBe('?q=one');
    expect(list()).toMatchObject({ q: 'one', entry: null });
    await travel(() => window.history.forward());
    expect(list().entry).toBe('5');
  });

  it('leaves no entry behind when it is closed on the page', async () => {
    const { list, set } = openList('');
    set({ entry: '7' });
    set({ entry: null });
    expect(list().entry).toBeNull();
    // What is chosen before the browser is back is written once it is.
    set({ q: 'two' });
    await popped();
    expect(list()).toMatchObject({ q: 'two', entry: null });
    expect(window.location.search).toBe('?q=two');
    await travel(() => window.history.back());
    expect(window.location.search).toBe('?q=before');
  });

  it('leaves none behind where the router has written its entry anew', async () => {
    const { set, rerender } = openList('q=one');
    const entries = window.history.length;
    const drop = () => act(() => window.history.replaceState({ router: 'its own' }, ''));
    set({ entry: '7' });
    drop();
    // It is put back once the page is drawn again, beside what the router keeps there.
    const kept = { router: 'its own', listUnderDrawer: 'q=one' };
    rerender();
    expect(window.history.state).toEqual(kept);
    drop();
    set({ entry: null });
    await popped();
    expect(window.location.search).toBe('?q=one');
    expect(window.history.state ?? {}).not.toHaveProperty('listUnderDrawer');
    set({ entry: '6' });
    expect(window.history.length).toBe(entries + 1);
  });

  it('adds one as the list stops being about one thing, which Back returns to', async () => {
    const aboutOf = ({ q }: List) => (q.startsWith('about:') ? q : null);
    goTo('q=about:elm');
    const page = renderHook(() => useQueryFilters(readList, writeList, drawerOf, aboutOf));
    const set = (next: Partial<List>) =>
      act(() => page.result.current[1]((current) => ({ ...current, ...next })));
    const entries = window.history.length;
    set({ q: 'about:oak' });
    expect(window.history.length).toBe(entries);
    set({ q: 'all' });
    set({ q: 'two' });
    expect(window.location.search).toBe('?q=two');
    expect(window.history.length).toBe(entries + 1);
    await travel(() => window.history.back());
    expect(page.result.current[0].q).toBe('about:oak');
    await travel(() => window.history.forward());
    expect(page.result.current[0].q).toBe('two');
    // Under an open drawer the list is an entry of its own already.
    await travel(() => window.history.back());
    set({ entry: '7' });
    set({ q: 'all', entry: null });
    expect(window.location.search).toBe('');
    await travel(() => window.history.back());
    expect(page.result.current[0]).toMatchObject({ q: 'about:oak', entry: null });
  });

  it('closes in place where a link opened it', () => {
    const { set } = openList('entry=7');
    const entries = window.history.length;
    set({ entry: '6' });
    set({ entry: null });
    expect(window.location.pathname + window.location.search).toBe('/admin/list');
    expect(window.history.length).toBe(entries);
  });
});
