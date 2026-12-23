// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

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
