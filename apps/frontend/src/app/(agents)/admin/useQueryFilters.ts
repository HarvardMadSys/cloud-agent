'use client';

import { useSearchParams } from 'next/navigation';
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react';

const LIST_UNDER = 'listUnderDrawer';

/**
 * A page's filters, read from the address bar and written back to it in place, so that Back, a
 * reload or a shared link opens the same rows. A query this page did not write (Back and Forward,
 * a link to it) replaces them; the one it wrote is already on screen.
 *
 * `read` and `write` convert between the query and the filters; pass module-level functions.
 * `write` answers null for a link the page cannot read: the address then keeps that link, which the
 * page reports, until something else is chosen.
 *
 * `drawer` names what is open in a drawer over the list, if anything. Opening it adds an entry to
 * the history, so that Back closes it; another one in the same drawer takes that entry over, and
 * closing it on the page goes back past it.
 */
export function useQueryFilters<F>(
  read: (query: string) => F,
  write: (filters: F) => string | null,
  drawer?: (filters: F) => string | null,
): [F, Dispatch<SetStateAction<F>>] {
  const query = useSearchParams()?.toString() ?? '';
  const [filters, setFilters] = useState(() => read(query));
  /** The query last read or written, so that this page's own is not read back as a link. */
  const seen = useRef(query);
  /** The browser is on its way back past the drawer's entry; nothing is written until it is. */
  const [leaving, setLeaving] = useState(false);
  const opened = useRef(drawer?.(filters) ?? null);
  useEffect(() => {
    setLeaving(false);
    if (query === seen.current) return;
    seen.current = query;
    setFilters(read(query));
  }, [query, read]);
  useEffect(() => {
    if (leaving) return;
    const before = opened.current;
    opened.current = drawer?.(filters) ?? null;
    const next = write(filters);
    if (next === null || next === seen.current) return;
    /** The query of the list under the drawer, on the entry that the drawer added. */
    const list: unknown = window.history.state?.[LIST_UNDER];
    const address = next ? `?${next}` : window.location.pathname;
    if (opened.current !== null && before === null) {
      window.history.pushState({ [LIST_UNDER]: seen.current }, '', address);
    } else if (opened.current === null && list === next) {
      setLeaving(true);
      window.history.back();
    } else {
      window.history.replaceState(
        opened.current !== null && typeof list === 'string' ? { [LIST_UNDER]: list } : null,
        '',
        address,
      );
    }
    seen.current = next;
  }, [filters, write, drawer, leaving]);
  return [filters, setFilters];
}
