'use client';

import { useSearchParams } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react';

import { forgetOpenedRow } from '@/components/features/admin/list/openedRow';

const LIST_UNDER = 'listUnderDrawer';

/** The query of the list under the drawer, on the entry of the history that the drawer added. */
function listUnder(): string | null {
  const list: unknown = window.history.state?.[LIST_UNDER];
  return typeof list === 'string' ? list : null;
}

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
 *
 * `about` names the things, if any, that a link held the list to. No control of the page can choose
 * one again, so giving one up adds an entry too, and Back returns to it.
 */
export function useQueryFilters<F>(
  read: (query: string) => F,
  write: (filters: F) => string | null,
  drawer?: (filters: F) => string | null,
  about?: (filters: F) => string[],
): [F, Dispatch<SetStateAction<F>>] {
  const query = useSearchParams()?.toString() ?? '';
  const [filters, setFilters] = useState(() => read(query));
  /** The query last read or written, so that this page's own is not read back as a link. */
  const seen = useRef(query);
  /** The browser is on its way back past the drawer's entry; nothing is written until it is. */
  const [leaving, setLeaving] = useState(false);
  const opened = useRef(drawer?.(filters) ?? null);
  /** `listUnder` of the entry shown. The router may write that entry anew without it. */
  const under = useRef<string | null>(null);
  useEffect(() => {
    under.current = listUnder();
  }, []);
  useEffect(() => {
    setLeaving(false);
    if (query === seen.current) return;
    seen.current = query;
    under.current = listUnder();
    setFilters(read(query));
  }, [query, read]);
  useEffect(() => {
    if (leaving) return;
    const before = opened.current;
    opened.current = drawer?.(filters) ?? null;
    const next = write(filters);
    if (next === null || next === seen.current) return;
    const list = under.current;
    const address = next ? `?${next}` : window.location.pathname;
    if (opened.current !== null && before === null) {
      under.current = seen.current;
      window.history.pushState({ [LIST_UNDER]: under.current }, '', address);
    } else if (opened.current === null && list === next) {
      under.current = null;
      setLeaving(true);
      window.history.back();
    } else if (list === null && about && about(filters).length < about(read(seen.current)).length) {
      window.history.pushState(null, '', address);
    } else {
      under.current = opened.current === null ? null : list;
      window.history.replaceState(
        under.current === null ? null : { [LIST_UNDER]: under.current },
        '',
        address,
      );
    }
    seen.current = next;
  }, [filters, read, write, drawer, about, leaving]);
  // The router drops it as what it fetched for the page arrives, which draws the page again. It is
  // put back for a reload, and for a return to this entry.
  useEffect(() => {
    if (under.current === null || listUnder() === under.current) return;
    if (window.location.search !== `?${seen.current}`) return;
    window.history.replaceState({ ...window.history.state, [LIST_UNDER]: under.current }, '');
  });
  const choose = useCallback<typeof setFilters>((next) => {
    forgetOpenedRow();
    setFilters(next);
  }, []);
  return [filters, choose];
}
