import { describe, expect, it } from 'vitest';

import { adminSandbox } from '@/test/adminSandboxes';

import {
  DEFAULT_SANDBOX_FILTERS,
  inView,
  isNarrowed,
  queryFromSandboxFilters,
  sandboxFiltersFromQuery,
  viewOf,
} from './filters';
import { selectSandboxes } from './inventory';

const CHOSEN = 'state=all&q=bravo&host=host-two&activity=idle&sort=owner&order=desc&archived=1';

describe('the filters in the address', () => {
  it('are read and written the same, also in one saved before the views', () => {
    const filters = sandboxFiltersFromQuery(`?${CHOSEN}`);
    expect(filters).toEqual({
      state: 'all',
      search: 'bravo',
      host: 'host-two',
      activity: 'idle',
      sort: { key: 'owner', direction: 'desc' },
      removed: 'too',
    });
    expect(queryFromSandboxFilters(filters)).toBe(CHOSEN);
  });

  it('leave out every default, and read a value the page does not offer as its default', () => {
    expect(queryFromSandboxFilters(DEFAULT_SANDBOX_FILTERS)).toBe('');
    expect(
      sandboxFiltersFromQuery('state=gone&activity=asleep&sort=size&order=sideways&archived=yes'),
    ).toEqual(DEFAULT_SANDBOX_FILTERS);
    // A sort's own direction is its default, and is left out.
    expect(sandboxFiltersFromQuery('sort=created').sort).toEqual({
      key: 'created',
      direction: 'desc',
    });
  });

  it.each(['running', 'stopped', 'removed'] as const)('hold the view %s', (view) => {
    const filters = { ...DEFAULT_SANDBOX_FILTERS, ...inView(view) };
    const back = sandboxFiltersFromQuery(queryFromSandboxFilters(filters));
    expect(viewOf(back)).toBe(view);
    expect(isNarrowed(back)).toBe(false);
  });

  it('are in no view for another state, or with the removed beside the others', () => {
    for (const query of ['state=lost', 'state=all', 'archived=1']) {
      const filters = sandboxFiltersFromQuery(query);
      expect(viewOf(filters)).toBeNull();
      expect(isNarrowed(filters)).toBe(true);
    }
  });
});

it('searches the repository, and the project with each of its repositories', () => {
  const none = { repo: null, project_name: null, project_repositories: [] };
  const project = { project_name: 'Checkout', project_repositories: ['org/api', 'org/web'] };
  const observations = [
    adminSandbox('alpha', { ...none, repo: 'org/bravo' }),
    adminSandbox('delta', { ...none, ...project }),
    adminSandbox('gamma', none),
  ].map((sandbox) => ({ sandbox, observedAtMs: 0 }));
  const found = (search: string) =>
    selectSandboxes(
      observations,
      { search, host: '', activity: 'all' },
      { key: 'id', direction: 'asc' },
    ).map(({ sandbox }) => sandbox.id);
  expect(found('org/bravo')).toEqual(['alpha']);
  expect(found('checkout')).toEqual(['delta']);
  expect(found('org/web')).toEqual(['delta']);
});
