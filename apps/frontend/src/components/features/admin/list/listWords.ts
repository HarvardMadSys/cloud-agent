import { createContext, useContext } from 'react';
import type { ListTimeWords } from './listTime';

/**
 * What a list says by itself. The console is in English, so these are, and a page in the
 * administrator's language gives its own. `what` is what the list has, such as `entries`.
 */
export interface ListWords {
  filter: string;
  sortAndFilter: string;
  views: string;
  removeFilter: (filter: string) => string;
  clearFilters: string;
  refresh: string;
  retry: string;
  selected: (count: number) => string;
  clearSelection: string;
  /** Opens the actions on ticked rows that have no room for a button. */
  moreActions: string;
  selectAll: string;
  select: (row: string) => string;
  loading: (what: string) => string;
  failed: (what: string) => string;
  noMatch: (what: string) => string;
  /** The rows are from an earlier read, at `time`. */
  stale: (time: string) => string;
  /** For the times that a list says; English unless given. */
  time?: ListTimeWords;
}

export const ENGLISH_LIST_WORDS: ListWords = {
  filter: 'Filter',
  sortAndFilter: 'Sort and filter',
  views: 'Show',
  removeFilter: (filter) => `Remove the filter ${filter}`,
  clearFilters: 'Clear filters',
  refresh: 'Refresh',
  retry: 'Try again',
  selected: (count) => `${count} selected`,
  clearSelection: 'Clear',
  moreActions: 'More',
  selectAll: 'Select all',
  select: (row) => `Select ${row}`,
  loading: (what) => `Loading ${what}…`,
  failed: (what) => `Could not load ${what}.`,
  noMatch: (what) => `No ${what} match`,
  stale: (time) => `Could not refresh. Showing ${time}.`,
};

const Words = createContext(ENGLISH_LIST_WORDS);

/** Around a list in another language than English. */
export const ListWordsProvider = Words.Provider;

export const useListWords = () => useContext(Words);
