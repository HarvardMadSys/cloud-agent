import { useEffect, type RefObject } from 'react';
import { isBareKey, KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';

const OWNS_KEYS = `${KEYBOARD_INPUT_SELECTOR}, [role="dialog"], dialog, [role="menu"]`;

/** Whether a key pressed at `target` is the page's, not that of a field, a dialog or a menu. */
function isPageKey(event: KeyboardEvent): boolean {
  if (!isBareKey(event)) return false;
  if (event.target instanceof Element && event.target.closest(OWNS_KEYS)) return false;
  return !document.querySelector('[aria-modal="true"]');
}

/** `/` goes to the list's search. */
export function useSearchKey(field: RefObject<HTMLInputElement>) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.key !== '/' || !field.current || !isPageKey(event)) return;
      event.preventDefault();
      field.current.focus();
      field.current.select();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [field]);
}

/** Marks the control that opens a row (`RowName`). */
export const ROW_OPENER = 'data-row-opener';

/** `j` and `k` move the focus to the next row and the one before, which Enter then opens. */
export function useRowKeys(table: RefObject<HTMLElement>) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if ((event.key !== 'j' && event.key !== 'k') || !isPageKey(event)) return;
      const row = document.activeElement?.closest('tr');
      // The rows of another list on the page.
      if (row && !table.current?.contains(row)) return;
      const openers = [...(table.current?.querySelectorAll<HTMLElement>(`[${ROW_OPENER}]`) ?? [])];
      const at = openers.findIndex((opener) => opener.closest('tr') === row);
      const next = openers[at < 0 ? 0 : at + (event.key === 'j' ? 1 : -1)];
      if (!next) return;
      event.preventDefault();
      next.focus();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [table]);
}
