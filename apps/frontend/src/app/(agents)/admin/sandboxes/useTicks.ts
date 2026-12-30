import { useCallback, useMemo, useState } from 'react';

import type { SandboxObservation } from './present';

export const keyOf = ({ sandbox }: SandboxObservation) => sandbox.id;

const NO_ROWS: SandboxObservation[] = [];

/**
 * The rows that are ticked and on screen: one that nobody sees is never acted on. `list` names the
 * list that is on, and another one starts without ticks.
 *
 * While the rows of a list are read (null), those before stay in the table, dimmed, and so do their
 * ticks: `waiting` is on. A notice in the place of the rows ends the ticks.
 */
export function useTicks(read: SandboxObservation[] | null, loading: boolean, list: string) {
  const [last, setLast] = useState(read ?? NO_ROWS);
  if (read && read !== last) setLast(read);
  const waiting = read === null && loading && last.length > 0;
  const shown = read ?? (waiting ? last : NO_ROWS);

  const [chosen, setChosen] = useState({ list, ids: new Set<string>() });
  const ticked = useMemo(
    () => (chosen.list === list ? shown.filter((row) => chosen.ids.has(keyOf(row))) : NO_ROWS),
    [shown, chosen, list],
  );
  const ids = useMemo(() => new Set(ticked.map(keyOf)), [ticked]);
  // One that has left the rows does not come back ticked.
  if (chosen.list !== list || ids.size !== chosen.ids.size) setChosen({ list, ids });

  const tick = useCallback(
    /** `next` takes the ticks over to another list, which the page itself turns to. */
    (keys: string[], on: boolean, next?: string) =>
      setChosen((current) => {
        const after = new Set(current.ids);
        for (const key of keys) {
          if (on) after.add(key);
          else after.delete(key);
        }
        return { list: next ?? current.list, ids: after };
      }),
    [],
  );
  const clear = useCallback(
    () => setChosen((current) => ({ ...current, ids: new Set<string>() })),
    [],
  );
  return { ticked, ids, waiting, tick, clear };
}
