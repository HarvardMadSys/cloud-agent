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
import { CONVERSATION_SEARCH_MAX_CHARS } from '@/lib/api/agents/threads';
import { arriveInPlace, leaveInPlace, placeIn } from '@/lib/inPlace';
import { UI_SHIFT_SM_PX } from '@/lib/motion';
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
        leaveInPlace(element, list, 'search', { place, shift: -UI_SHIFT_SM_PX });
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
  /** The list's grouping and order, which sit beside the search field. */
  viewMenu?: ReactNode;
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
      className="mb-3 space-y-1.5 px-1"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="flex min-w-0 items-center">
        <div className="flex min-w-0 flex-1 items-center gap-1 rounded-lg border border-border bg-surface pl-2.5 pr-1 transition-colors focus-within:border-focus focus-within:ring-1 focus-within:ring-focus">
          <svg
            className="h-3.5 w-3.5 shrink-0 text-muted"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            aria-hidden="true"
          >
            <circle cx="10" cy="10" r="6.5" />
            <path d="m15 15 5 5" />
          </svg>
          <input
            ref={inputRef}
            value={query}
            // The API's limit: a longer search is refused, not truncated.
            maxLength={CONVERSATION_SEARCH_MAX_CHARS}
            aria-label={t('sidebar.search')}
            placeholder={t('sidebar.searchPlaceholder')}
            onChange={(event) => onQueryChange(event.target.value)}
            onKeyDown={onInputKeyDown}
            className="min-w-0 flex-1 bg-transparent px-1 py-2 text-[13px] text-foreground outline-none placeholder:text-muted"
          />
          <Tooltip content={`${t('sidebar.closeSearch')} (Esc)`}>
            <button
              type="button"
              onClick={onClose}
              aria-label={t('sidebar.closeSearch')}
              className="ui-focus-ring ui-press flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted hover:bg-surface-hover hover:text-foreground"
            >
              <svg
                className="h-3.5 w-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <path d="m7 7 10 10M17 7 7 17" strokeLinecap="round" />
              </svg>
            </button>
          </Tooltip>
        </div>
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
          <svg
            className="h-3.5 w-3.5 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            aria-hidden="true"
          >
            <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.5h7A1.5 1.5 0 0 1 19 10v7a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 3 17V7.5Z" />
          </svg>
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
