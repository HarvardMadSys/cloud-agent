import {
  useLayoutEffect,
  useRef,
  type KeyboardEventHandler,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import { CloseIcon, FolderIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { CONVERSATION_SEARCH_MAX_CHARS } from '@/lib/api/agents/threads';
import { placeIn } from '@/lib/geometry';
import { arriveInPlace, leaveAsCopy } from '@/lib/inPlace';
import { UI_SHIFT_SM_PX } from '@/lib/motion';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { projectTitle } from './conversations';

/**
 * The panel settles into the room the list makes for it, and leaves it fading
 * as the list closes up (`useFlipRows` moves the list). Its field has focus
 * from the first frame. Closed half way it turns back from where it is, and
 * so does one opened again while it leaves.
 */
function useSearchPanel(panel: RefObject<HTMLDivElement>) {
  useLayoutEffect(() => {
    const element = panel.current;
    const list = element?.offsetParent;
    element?.querySelector('input')?.focus();
    if (!element || !(list instanceof HTMLElement)) return;
    arriveInPlace(element, list, 'search', -2 * UI_SHIFT_SM_PX);
    return () => {
      const place = placeIn(list, element);
      queueMicrotask(() => {
        // Gone with the list, or not gone at all: a development build runs
        // every cleanup once on mount.
        if (!place || element.isConnected || !list.isConnected) return;
        leaveAsCopy(element, list, 'search', { place, shift: -UI_SHIFT_SM_PX });
      });
    };
  }, [panel]);
}

export function SearchControls({
  inputRef,
  query,
  onQueryChange,
  scope,
  onScopeChange,
  activeRepo,
  includeArchived,
  onIncludeArchivedChange,
  onClose,
  onInputKeyDown,
  viewMenu,
}: {
  inputRef: Ref<HTMLInputElement>;
  query: string;
  onQueryChange: (value: string) => void;
  scope: string;
  onScopeChange: (value: 'all' | 'current') => void;
  activeRepo: string | null;
  includeArchived: boolean;
  onIncludeArchivedChange: (value: boolean) => void;
  onClose: () => void;
  onInputKeyDown: KeyboardEventHandler<HTMLInputElement>;
  viewMenu: ReactNode;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  useSearchPanel(panel);
  const currentOnly = scope === 'current';
  const chipClass = (selected: boolean) =>
    `ui-focus-ring ui-press inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-md px-2 py-1 text-xs disabled:cursor-default ${
      selected
        ? 'bg-crimson/[0.08] text-crimson-dark hover:bg-crimson/15 dark:bg-crimson/20 dark:text-rose-300 dark:hover:bg-crimson/30'
        : 'text-muted hover:bg-surface-hover hover:text-foreground disabled:hover:bg-transparent disabled:hover:text-muted'
    }`;
  return (
    <div
      ref={panel}
      className="mb-3 space-y-1.5"
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.stopPropagation();
        if (isComposingText(event.nativeEvent)) return;
        event.preventDefault();
        onClose();
      }}
    >
      <div className="flex min-w-0 items-center">
        <SearchField
          ref={inputRef}
          size="lg"
          // Escape closes the search; in a search input it would only empty the field.
          type="text"
          value={query}
          // The API refuses a longer search.
          maxLength={CONVERSATION_SEARCH_MAX_CHARS}
          label={t('sidebar.search')}
          placeholder={t('sidebar.searchPlaceholder')}
          onChange={onQueryChange}
          onKeyDown={(event) => {
            if (!isComposingText(event.nativeEvent)) onInputKeyDown(event);
          }}
          className="flex-1 !text-[13px]"
        >
          <Tooltip content={`${t('sidebar.closeSearch')} (Esc)`}>
            <button
              type="button"
              onClick={onClose}
              aria-label={t('sidebar.closeSearch')}
              className="ui-focus-ring ui-press flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted hover:bg-surface-hover hover:text-foreground"
            >
              <CloseIcon size={14} />
            </button>
          </Tooltip>
        </SearchField>
        {viewMenu}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-x-1 gap-y-0.5">
        <button
          type="button"
          aria-label={t('sidebar.searchScope')}
          aria-pressed={currentOnly}
          disabled={!activeRepo}
          title={
            !activeRepo
              ? t('sidebar.searchScopeUnavailable')
              : currentOnly
                ? t('sidebar.searchAllProjects')
                : t('sidebar.searchCurrentProject', { repo: projectTitle(activeRepo, t) })
          }
          onClick={() => onScopeChange(currentOnly ? 'all' : 'current')}
          className={chipClass(currentOnly)}
        >
          <FolderIcon size={14} />
          <span className="truncate">
            {t(currentOnly ? 'sidebar.currentProject' : 'sidebar.allProjects')}
          </span>
        </button>
        <button
          type="button"
          aria-label={t('sidebar.includeArchived')}
          aria-pressed={includeArchived}
          title={t('sidebar.includeArchived')}
          onClick={() => onIncludeArchivedChange(!includeArchived)}
          className={chipClass(includeArchived)}
        >
          <svg
            className="h-3.5 w-3.5 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            aria-hidden="true"
          >
            <path
              d="M4 7.5h16m-14 0V20h12V7.5M5 4h14l1 3.5H4L5 4Zm5 7h4"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span className="truncate">{t('sidebar.includeArchived')}</span>
        </button>
      </div>
    </div>
  );
}
