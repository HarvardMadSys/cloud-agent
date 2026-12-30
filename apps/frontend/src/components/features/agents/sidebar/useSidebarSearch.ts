import { useCallback, useEffect, useState, type RefObject } from 'react';
import { matchesShortcut, type KeyboardShortcuts } from '@/lib/keyboardShortcuts';
import { useSearchText } from '@/lib/useSearchText';
import type { ConversationReader } from './sidebarReadQueue';
import { useConversationList } from './useConversationList';

/**
 * `searching` is true while the search is open and a query or a filter narrows it; until then the
 * sidebar shows its lists.
 */
export function useSearchState() {
  const [searchOpen, setSearchOpen] = useState(false);
  const [debounced, setDebounced] = useState('');
  const [query, setQuery] = useSearchText(debounced, setDebounced);
  const [scope, setScope] = useState('all');
  const [includeArchived, setIncludeArchived] = useState(false);
  const searching = searchOpen && (query.trim() !== '' || scope !== 'all' || includeArchived);
  return {
    searchOpen,
    setSearchOpen,
    query,
    setQuery,
    debounced,
    scope,
    setScope,
    includeArchived,
    setIncludeArchived,
    searching,
  };
}

type SearchState = ReturnType<typeof useSearchState>;

/**
 * The search results. The current-project scope goes back to all projects when no project is open.
 */
export function useSearchResults(
  { query, debounced, scope, setScope, includeArchived, searching }: SearchState,
  {
    active,
    activeRepo,
    userId,
    refresh,
    activityMoved,
    readPage,
  }: {
    active: boolean;
    activeRepo: string | null;
    userId: string | undefined;
    refresh: number;
    activityMoved: number;
    readPage: ConversationReader;
  },
) {
  const search = useConversationList({
    q: debounced,
    repo: scope === 'current' ? (activeRepo ?? undefined) : undefined,
    includeArchived,
    enabled: active && searching && debounced === query.trim(),
    userId,
    refresh,
    reorder: activityMoved,
    readPage,
  });
  useEffect(() => {
    if (!activeRepo) setScope('all');
  }, [activeRepo, setScope]);
  return search;
}

/** A phone's search that was only touched closes with the list, which opens as a list again. */
export function useSearchClosesWithList(
  { searching, setSearchOpen }: SearchState,
  closed: boolean | undefined,
) {
  useEffect(() => {
    if (closed && !searching) setSearchOpen(false);
  }, [closed, searching, setSearchOpen]);
}

/**
 * Opening the search with its shortcut, and closing it, which clears it and gives focus back to the
 * search button.
 */
export function useSearchShortcut(
  { setSearchOpen, setQuery, setScope, setIncludeArchived }: SearchState,
  {
    active,
    collapsed,
    shortcuts,
    searchInput,
    searchButton,
  }: {
    active: boolean;
    collapsed: boolean;
    shortcuts: KeyboardShortcuts;
    searchInput: RefObject<HTMLInputElement>;
    searchButton: RefObject<HTMLButtonElement>;
  },
) {
  const closeSearch = useCallback(() => {
    setSearchOpen(false);
    setQuery('');
    setScope('all');
    setIncludeArchived(false);
    searchButton.current?.focus();
  }, [searchButton, setIncludeArchived, setQuery, setScope, setSearchOpen]);
  useEffect(() => {
    if (!active) return;
    const keydown = (event: KeyboardEvent) => {
      if (matchesShortcut(event, shortcuts.search) && !collapsed) {
        event.preventDefault();
        if (event.repeat) return;
        // Search must not pull focus out of a modal, including one portaled outside the sidebar.
        if (
          [...document.querySelectorAll('[aria-modal="true"], dialog[open]')].some(
            (dialog) => !dialog.closest('[hidden], [aria-hidden="true"]'),
          )
        ) {
          return;
        }
        // The field takes focus itself as it opens (`SearchControls`); one
        // that is open already takes it back here.
        setSearchOpen(true);
        searchInput.current?.focus();
      }
    };
    document.addEventListener('keydown', keydown);
    return () => document.removeEventListener('keydown', keydown);
  }, [active, collapsed, shortcuts.search, searchInput, setSearchOpen]);
  return closeSearch;
}
