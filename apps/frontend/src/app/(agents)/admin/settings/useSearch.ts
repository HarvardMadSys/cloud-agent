'use client';

import { useSearchParams } from 'next/navigation';
import { useEffect, useState, type RefObject } from 'react';

import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';

import type { Only } from './ListChips';
import { SETTINGS } from './subjects';

const LISTS: readonly string[] = ['changed', 'setup'] satisfies Only[];

/**
 * What is typed in Find a setting, and the list a chip of All settings opened, which has an
 * address. Moving to another page of the settings ends a search.
 */
export function useSearch(subject: string | null, visits: number, go: (href: string) => void) {
  const show = useSearchParams().get('show');
  const only = subject === null && show && LISTS.includes(show) ? (show as Only) : null;
  const place = [subject, only, visits].join(' ');
  const [typed, setTyped] = useState({ place, query: '' });
  const query = typed.place === place ? typed.query : '';
  const clear = () => setTyped({ place, query: '' });
  return {
    query,
    /** The same without the spaces around it. */
    asked: query.trim(),
    only,
    searching: query.trim() !== '' || only !== null,
    setQuery: (text: string) => setTyped({ place, query: text }),
    clear,
    /** Every setting again with null. */
    showOnly: (list: Only | null) => go(list ? `${SETTINGS}?show=${list}` : SETTINGS),
    showAll: () => {
      clear();
      if (only) go(SETTINGS);
    },
  };
}

/** `/` goes to the field, unless something else takes what is typed. */
export function useFindShortcut(field: RefObject<HTMLInputElement | null>) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.defaultPrevented) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if ((event.target as Element).closest?.(KEYBOARD_INPUT_SELECTOR)) return;
      // Not from under a dialog, nor on a phone's page of one subject, which has no field.
      if (document.querySelector('[aria-modal="true"], dialog[open]')) return;
      if (!field.current?.getClientRects().length) return;
      event.preventDefault();
      field.current.focus();
      field.current.select();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [field]);
}
