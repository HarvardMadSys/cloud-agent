import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { matchesShortcut, type KeyboardShortcuts } from '@/lib/keyboardShortcuts';
import { useSearchText } from '@/lib/useSearchText';
import type { ConversationReader } from './sidebarReadQueue';
import { useConversationList } from './useConversationList';

/**
 * The search over the lists. `searching` is true while it is open and a query or a filter narrows
 * it; until then the sidebar shows its lists. Closing it clears it and gives focus back to its
 * button.
 */
export function useSidebarSearch({
  active,
  collapsed,
  phone,
  shortcuts,
}: {
  active: boolean;
  collapsed: boolean;
  phone: boolean | undefined;
  shortcuts: KeyboardShortcuts;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const [debounced, setDebounced] = useState('');
  const [query, setQuery] = useSearchText(debounced, setDebounced);
  const [scope, setScope] = useState('all');
  const [includeArchived, setIncludeArchived] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const resultList = useRef<HTMLDivElement>(null);
  const searching = isOpen && (query.trim() !== '' || scope !== 'all' || includeArchived);
  const open = useCallback(() => setIsOpen(true), []);
  const allProjects = useCallback(() => setScope('all'), []);
  const close = useCallback(() => {
    setIsOpen(false);
    setQuery('');
    setScope('all');
    setIncludeArchived(false);
    button.current?.focus();
  }, [setQuery]);
  // A phone's search that was only touched closes with the list, which opens as a list again.
  const leftUntouched = phone && collapsed && !searching;
  useEffect(() => {
    if (leftUntouched) setIsOpen(false);
  }, [leftUntouched]);
  useEffect(() => {
    if (!active) return;
    const keydown = (event: globalThis.KeyboardEvent) => {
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
        open();
        input.current?.focus();
      }
    };
    document.addEventListener('keydown', keydown);
    return () => document.removeEventListener('keydown', keydown);
  }, [active, collapsed, shortcuts.search, open]);
  const onInputKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (!['ArrowDown', 'Enter'].includes(event.key)) return;
    event.preventDefault();
    const first = resultList.current?.querySelector<HTMLAnchorElement>('[data-search-result]');
    if (event.key === 'Enter') first?.click();
    else first?.focus();
  };
  return {
    isOpen,
    open,
    close,
    searching,
    /** The words the results are for, and whether they are the ones in the field. */
    words: debounced,
    settled: debounced === query.trim(),
    allProjects,
    button,
    input,
    resultList,
    controls: {
      inputRef: input,
      query,
      onQueryChange: setQuery,
      scope,
      onScopeChange: setScope,
      includeArchived,
      onIncludeArchivedChange: setIncludeArchived,
      onClose: close,
      onInputKeyDown,
    },
  };
}

/** The results. The search is over all projects again once no project is open. */
export function useSearchResults(
  {
    words,
    settled,
    searching,
    allProjects,
    controls: { scope, includeArchived },
  }: ReturnType<typeof useSidebarSearch>,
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
  const results = useConversationList({
    q: words,
    repo: scope === 'current' ? (activeRepo ?? undefined) : undefined,
    includeArchived,
    enabled: active && searching && settled,
    userId,
    refresh,
    reorder: activityMoved,
    readPage,
  });
  useEffect(() => {
    if (!activeRepo) allProjects();
  }, [activeRepo, allProjects]);
  return results;
}
