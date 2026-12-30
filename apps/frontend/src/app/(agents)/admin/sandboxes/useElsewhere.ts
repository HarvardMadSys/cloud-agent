import { useMemo } from 'react';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { useShownNames } from '../accountNames';
import type { useHostServers } from '../serverNames';
import { inView, viewOf, type SandboxFilters } from './filters';
import { selectSandboxes } from './inventory';
import type { SandboxObservation } from './present';
import { useSandboxInventory } from './useSandboxInventory';

type Held = Pick<SandboxFilters, 'state' | 'removed'>;

/** Where else a search finds sandboxes, and how many. */
export interface Match {
  where: string;
  count: number;
  /** What the list is held to there. */
  held: Held;
}

const PLACES: { where: string; held: Held; has: (sandbox: AdminSandbox) => boolean }[] = [
  {
    where: 'under Running',
    held: inView('running'),
    has: ({ state, archived_at }) => state === 'running' && !archived_at,
  },
  {
    where: 'under Stopped',
    held: inView('stopped'),
    has: ({ state, archived_at }) => state === 'stopped' && !archived_at,
  },
  // Lost ones and those with only a checkpoint, for example, which no view has.
  {
    where: 'in another state',
    held: { state: 'all', removed: 'hidden' },
    has: ({ state, archived_at }) => !['running', 'stopped'].includes(state) && !archived_at,
  },
  {
    where: 'under Removed',
    held: inView('removed'),
    has: ({ archived_at }) => Boolean(archived_at),
  },
];

const NONE: SandboxObservation[] = [];

/** The list on screen, as it was last read. */
type Listed = Pick<ReturnType<typeof useSandboxInventory>, 'snapshot' | 'error'>;

/**
 * What a search finds in the lists beside the view on screen, for which every sandbox is read. The
 * list of the removed ones has read them all itself. The filter of what they do is left out: only
 * running ones do anything. Null while nothing is sought.
 */
export function useElsewhere(
  filters: SandboxFilters,
  listed: Listed,
  servers: ReturnType<typeof useHostServers>,
  onDenied: () => void,
): { matches: Match[] | null; failed: boolean; refresh: () => void } | null {
  const { search, host, sort } = filters;
  const view = viewOf(filters);
  const off = view === null || search.trim() === '';
  const inList = view === 'removed';
  const own = useSandboxInventory('all', true, onDenied, { off: off || inList });
  const { snapshot, error } = inList ? listed : own;
  const all = (!off && snapshot?.sandboxes) || NONE;
  const owner = useShownNames(all.map(({ sandbox }) => sandbox.user_id));
  const matches = useMemo(() => {
    const names = { host: (id: string) => servers.get(id)?.name, owner };
    const found = selectSandboxes(all, { search, host, activity: 'all' }, sort, names);
    return PLACES.map(({ has, ...place }) => ({
      ...place,
      count: found.filter(({ sandbox }) => has(sandbox)).length,
    })).filter(({ held, count }) => count > 0 && held !== (view && inView(view)));
  }, [all, search, host, sort, servers, owner, view]);
  if (off) return null;
  return {
    matches: snapshot && matches,
    failed: error !== null && !snapshot,
    refresh: own.refresh,
  };
}
