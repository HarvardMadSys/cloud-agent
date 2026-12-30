'use client';

import { useEffect, useRef, useState } from 'react';
import { useBackCloses } from '@/lib/backCloses';

/** One page of the sheet at a time, as tall as the first one, so that the sheet stays still. */
export function useSheetPages<Page extends string>(first: Page | null = null) {
  const [page, setPage] = useState(first);
  const [height, setHeight] = useState<number>();
  const list = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const left = useRef(page);
  const rows = useRef<Partial<Record<Page, HTMLButtonElement | null>>>({});
  useEffect(() => {
    if (left.current === page) return;
    const row = left.current && rows.current[left.current];
    left.current = page;
    (page ? back.current : row)?.focus({ preventScroll: true });
  }, [page]);
  const leave = () => setPage(null);
  useBackCloses(page !== null && page !== first, leave);
  return {
    page,
    height,
    list,
    back,
    leave,
    /** For the row that opens `to`; `before` reads what that page shows. */
    row: (to: Page, before?: () => void) => ({
      opens: true,
      rowRef: (element: HTMLButtonElement | null) => {
        rows.current[to] = element;
      },
      onClick: () => {
        before?.();
        setHeight(list.current?.offsetHeight);
        setPage(to);
      },
    }),
  };
}
