import { useCallback, useState } from 'react';

import type { AdminSandboxState } from '@/lib/api/adminSandboxes';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { sandboxCount } from '../reads/sandboxes';
import { useAdminRead } from '../useAdminRead';
import { viewOf, type SandboxFilters } from './filters';
import type { SandboxInventorySnapshot } from './inventorySync';
import type { OldRead } from './OldReads';
import type { SandboxObservation } from './present';
import { REFRESH_MS, useSandboxInventory } from './useSandboxInventory';

type State = AdminSandboxState | 'all';

/** The list on screen, as it was last read. */
interface Listed {
  snapshot: SandboxInventorySnapshot | null;
  error: string | null;
}

/** Whether a list with these filters has every sandbox of another one, which it then counts too. */
const holds = (list: SandboxFilters, state: State, removed: boolean) =>
  (list.state === 'all' || list.state === state) && (list.removed !== 'hidden' || !removed);

const countOf = (rows: SandboxObservation[], state: State, removed: boolean) =>
  rows.filter(
    ({ sandbox }) =>
      (state === 'all' || sandbox.state === state) && (removed || !sandbox.archived_at),
  ).length;

function oldRead(
  what: OldRead['what'],
  observedAt: string | undefined,
  reason: string | null,
): OldRead | null {
  if (reason === null) return null;
  return { what, readAt: observedAt === undefined ? null : Date.parse(observedAt), reason };
}

/** How many sandboxes a list has: from the one on screen where that knows, else counted. */
function useCount(
  filters: SandboxFilters,
  { snapshot, error }: Listed,
  [state, removed]: [state: State, removed: boolean],
  nonce: number,
  onDenied: () => void,
) {
  const told = holds(filters, state, removed) && (snapshot !== null || error === null);
  const read = useAdminRead(useAdminView(sandboxCount, state, removed), nonce, onDenied, !told);
  if (told && snapshot) return { count: countOf(snapshot.sandboxes, state, removed), old: null };
  const { data } = read;
  return {
    count: data?.count ?? null,
    old: told ? null : oldRead('counts', data?.observedAt, read.error),
  };
}

/** The oldest of the counts whose read failed. */
const oldest = (reads: (OldRead | null)[]): OldRead | null =>
  reads.reduce(
    (first, read) => (read && (!first || (read.readAt ?? 0) < (first.readAt ?? 0)) ? read : first),
    null,
  );

/**
 * The running sandboxes, which the figures count, and how many the views have. The list on screen
 * says what it can. Beside another list the running ones are read by what has changed, and what no
 * list has is only counted. `old` is what is shown from before a read that failed.
 *
 * A sandbox that was removed from the list is in none of the figures, even one that is still
 * recorded as running: they say what the Running view holds.
 */
export function useFleet(filters: SandboxFilters, listed: Listed, onDenied: () => void) {
  const inList = viewOf(filters) === 'running';
  // What the figures last showed stands while the reads change over.
  const [last, setLast] = useState<SandboxInventorySnapshot | null>(null);
  const own = useSandboxInventory('running', false, onDenied, { off: inList, from: last });
  const read = inList ? listed : own;
  if (read.snapshot && read.snapshot !== last) setLast(read.snapshot);
  const running = read.snapshot ?? last;

  const [nonce, setNonce] = useState(0);
  const count = useCallback(() => setNonce((value) => value + 1), []);
  usePoll(count, REFRESH_MS);
  const stopped = useCount(filters, listed, ['stopped', false], nonce, onDenied);
  const onTheList = useCount(filters, listed, ['all', false], nonce, onDenied);
  const all = useCount(filters, listed, ['all', true], nonce, onDenied);

  const refreshOwn = own.refresh;
  const refresh = useCallback(() => {
    refreshOwn();
    count();
  }, [refreshOwn, count]);

  // Over rows from before the list says it itself, for the figures too.
  const saidByList = inList && listed.snapshot !== null;
  const figures = saidByList ? null : oldRead('figures', running?.observedAt, read.error);
  const old = [figures, oldest([stopped.old, onTheList.old, all.old])].filter(
    (one): one is OldRead => one !== null,
  );
  return {
    running: running?.sandboxes ?? null,
    readAtMs: running?.appliedAtMs,
    counts: {
      running: running?.sandboxes.length ?? null,
      stopped: stopped.count,
      removed:
        all.count === null || onTheList.count === null
          ? null
          : Math.max(0, all.count - onTheList.count),
    },
    old,
    refresh,
  };
}
