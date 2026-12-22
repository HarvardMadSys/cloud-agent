import { useCallback, useEffect, useState, type RefObject } from 'react';
import { matchesShortcut, type KeyboardShortcuts } from '@/lib/keyboardShortcuts';
import { useConversationList } from './useConversationList';

/**
 * The sidebar search's state. `searching` is true while the search is open and
 * a query or a filter narrows it; until then the sidebar shows its lists.
 */
export function useSearchState() {
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [scope, setScope] = useState('all');
  const [includeArchived, setIncludeArchived] = useState(false);
  const searching = searchOpen && (query.trim() !== '' || scope !== 'all' || includeArchived);
  return {
    searchOpen,
    setSearchOpen,
    query,
    setQuery,
    debounced,
    setDebounced,
    scope,
    setScope,
    includeArchived,
    setIncludeArchived,
    searching,
  };
}

type SearchState = ReturnType<typeof useSearchState>;

/**
 * The search results. The query is read 250 ms after the last keystroke, and
 * the current-project scope goes back to all projects when no project is open.
 */
export function useSearchResults(
  { query, debounced, setDebounced, scope, setScope, includeArchived, searching }: SearchState,
  {
    active,
    activeRepo,
    userId,
    refresh,
    activityMoved,
  }: {
    active: boolean;
    activeRepo: string | null;
    userId: string | undefined;
    refresh: number;
    activityMoved: number;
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
  });
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query, setDebounced]);
  useEffect(() => {
    if (!activeRepo) setScope('all');
  }, [activeRepo, setScope]);
  return search;
}

/**
 * Opening the search with its shortcut, and closing it. The shortcut does
 * nothing while a dialog is open. Closing clears the query and the filters and
 * gives focus back to the search button.
 */
export function useSearchShortcut(
  { setSearchOpen, setQuery, setDebounced, setScope, setIncludeArchived }: SearchState,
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
    setDebounced('');
    setScope('all');
    setIncludeArchived(false);
    searchButton.current?.focus();
  }, [searchButton, setDebounced, setIncludeArchived, setQuery, setScope, setSearchOpen]);
  useEffect(() => {
    if (!active) return;
    const keydown = (event: KeyboardEvent) => {
      if (matchesShortcut(event, shortcuts.search) && !collapsed) {
        event.preventDefault();
        if (event.repeat) return;
        // Search must not pull focus out of a modal, including dialogs that
        // render through a portal outside the sidebar.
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
