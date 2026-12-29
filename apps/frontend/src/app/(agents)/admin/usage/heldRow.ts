import { useCallback, useEffect, useLayoutEffect, useRef } from 'react';

/** In place of a row's key, which is never empty. */
const NO_ROW = '';

/** The button of a ranked user or model, named by its key. */
function rankedRow(key: string): HTMLElement | undefined {
  const rows = document.querySelectorAll<HTMLElement>('button[data-ranked]');
  return [...rows].find(({ dataset }) => dataset.ranked === key);
}

function scrollerOf(element: HTMLElement): Element {
  for (let box = element.parentElement; box; box = box.parentElement)
    if (/auto|scroll/.test(getComputedStyle(box).overflowY)) return box;
  return document.documentElement;
}

/**
 * The rows, or the button that let go of one, can go while other figures are read, and the focus
 * with them. True once the row has it, or something else does.
 */
function focusRow(key: string): boolean {
  const { activeElement } = document;
  if (activeElement !== document.body)
    return activeElement instanceof HTMLElement && activeElement.dataset.ranked !== key;
  const row = rankedRow(key);
  row?.focus({ preventScroll: true });
  return row !== undefined;
}

/**
 * Keeps a ranked row where it was pressed while the figures over it change their height, and the
 * focus on it. `press` is for a press on the row, `letGo` for one on what names it elsewhere, or
 * names something without a row. `onGone` takes the focus where there is no such row.
 */
export function useHeldRow(loading: boolean, onGone: () => void) {
  const focused = useRef<string | null>(null);
  const place = useRef<{ key: string; top: number; end: () => void } | null>(null);

  const press = useCallback((key: string) => {
    focused.current = key;
    place.current?.end();
    const row = rankedRow(key);
    if (!row) return;
    const scroller = scrollerOf(row);
    const topOf = () => rankedRow(key)?.getBoundingClientRect().top;
    // Whoever scrolls meanwhile takes the row along.
    const scrolled = () => {
      const top = topOf();
      if (place.current && top !== undefined) place.current.top = top;
    };
    scroller.addEventListener('scroll', scrolled, { passive: true });
    place.current = {
      key,
      top: row.getBoundingClientRect().top,
      end: () => {
        scroller.removeEventListener('scroll', scrolled);
        place.current = null;
      },
    };
  }, []);
  const letGo = useCallback((key: string | null) => {
    focused.current = key ?? NO_ROW;
  }, []);

  // The rows can come with any later answer, so both look after each one.
  useLayoutEffect(() => {
    const held = place.current;
    if (!held) return;
    const row = rankedRow(held.key);
    if (row) {
      const moved = row.getBoundingClientRect().top - held.top;
      if (Math.abs(moved) >= 1) scrollerOf(row).scrollTop += moved;
    }
    if (!loading) held.end();
  });
  useEffect(() => () => place.current?.end(), []);
  useEffect(() => {
    const key = focused.current;
    if (key === null) return;
    const taken = focusRow(key);
    // A row can still come with a later answer.
    if (!taken && loading && key !== NO_ROW) return;
    focused.current = null;
    if (document.activeElement === document.body) onGone();
  });
  return { press, letGo };
}
