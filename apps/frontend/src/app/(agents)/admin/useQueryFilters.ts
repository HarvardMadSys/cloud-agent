'use client';

import { useSearchParams } from 'next/navigation';
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react';

/**
 * A page's filters, read from the address bar and written back to it in place, so that Back, a
 * reload or a shared link opens the same rows. A query this page did not write (Back and Forward,
 * a link to it) replaces them; the one it wrote is already on screen.
 *
 * `read` and `write` convert between the query and the filters; pass module-level functions.
 * `write` answers null for a link the page cannot read: the address then keeps that link, which the
 * page reports, until something else is chosen.
 */
export function useQueryFilters<F>(
  read: (query: string) => F,
  write: (filters: F) => string | null,
): [F, Dispatch<SetStateAction<F>>] {
  const query = useSearchParams()?.toString() ?? '';
  const [filters, setFilters] = useState(() => read(query));
  /** The query last read or written, so that this page's own is not read back as a link. */
  const seen = useRef(query);
  useEffect(() => {
    if (query === seen.current) return;
    seen.current = query;
    setFilters(read(query));
  }, [query, read]);
  useEffect(() => {
    const next = write(filters);
    if (next === null || next === seen.current) return;
    seen.current = next;
    window.history.replaceState(null, '', next ? `?${next}` : window.location.pathname);
  }, [filters, write]);
  return [filters, setFilters];
}
