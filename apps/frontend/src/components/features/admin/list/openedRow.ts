import { useLayoutEffect, type MouseEvent, type RefObject } from 'react';
import { ROW_OPENER } from './listKeyboard';

// The row whose page was opened is kept in the list's own entry of the history, so that Back, from
// however far, returns to it, and a new visit of the list does not. A change of the filters writes
// the entry anew, without it.

const OPENED_ROW = 'openedRow';

interface OpenedRow {
  key: string;
  /** How far it was below the top of what scrolls the page. */
  top: number;
}

const topOf = (row: Element) =>
  row.getBoundingClientRect().top - (row.closest('main')?.getBoundingClientRect().top ?? 0);

/** As a press on a row's link leaves the list in this tab. */
export function rememberRow({ target, button, ...keys }: MouseEvent<HTMLElement>) {
  if (button !== 0 || keys.metaKey || keys.ctrlKey || keys.shiftKey || keys.altKey) return;
  const row =
    target instanceof Element && target.closest(`a[${ROW_OPENER}]`)?.closest<HTMLElement>('tr');
  if (!row || row.dataset.row === undefined) return;
  const opened: OpenedRow = { key: row.dataset.row, top: topOf(row) };
  // With the state it has, which the router reads.
  window.history.replaceState({ ...window.history.state, [OPENED_ROW]: opened }, '');
}

/** The row that this entry of the history was left by. */
export function openedRow(): OpenedRow | null {
  return (window.history.state?.[OPENED_ROW] as OpenedRow | undefined) ?? null;
}

/**
 * As the rows are drawn, puts the one they were left by where it was on the screen, with the focus
 * on its name. Not where the reader has the focus somewhere already.
 */
export function useReturnToRow(table: RefObject<HTMLElement>, opened: OpenedRow | null) {
  useLayoutEffect(() => {
    if (!opened || (document.activeElement ?? document.body) !== document.body) return;
    const row = [...(table.current?.querySelectorAll<HTMLElement>('[data-row]') ?? [])].find(
      ({ dataset }) => dataset.row === opened.key,
    );
    if (!row) return;
    const scroller = row.closest('main');
    if (scroller) scroller.scrollTop += topOf(row) - opened.top;
    row.querySelector<HTMLElement>(`[${ROW_OPENER}]`)?.focus({ preventScroll: true });
  }, [table, opened]);
}
