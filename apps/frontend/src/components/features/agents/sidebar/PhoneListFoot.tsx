'use client';

import Link from 'next/link';
import { useRef } from 'react';
import { useT } from '@/components/providers';
import { buttonClass } from '@/components/ui/Button';
import { CloseIcon, PencilIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { CONVERSATION_SEARCH_MAX_CHARS } from '@/lib/api/agents/threads';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { returnToPage } from '../sectionOpening';
import { SearchFilters, type SearchControlsProps } from './SearchControls';

const ROUND =
  'ui-focus-ring ui-press ui-icon-in inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full';

/**
 * What a thumb reaches in a phone's task list: the search, and New task beside it. While a search
 * is open its filters are over the field, and a button that ends it is in New task's place.
 */
export function PhoneListFoot({
  open,
  onOpen,
  atNewTask,
  inputRef,
  query,
  onQueryChange,
  onClose,
  onInputKeyDown,
  ...filters
}: SearchControlsProps & {
  open: boolean;
  onOpen: () => void;
  /** The page beside the list is New task. */
  atNewTask: boolean;
}) {
  const t = useT();
  const newTask = useRef<HTMLAnchorElement>(null);
  const close = () => {
    onClose();
    // The button that had the focus is gone.
    requestAnimationFrame(() => newTask.current?.focus());
  };
  return (
    <div
      className="shrink-0 px-3 pb-[max(0px,calc(0.625rem-var(--ui-safe-bottom)))] pt-2"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !open) return;
        event.stopPropagation();
        if (isComposingText(event.nativeEvent)) return;
        event.preventDefault();
        close();
      }}
    >
      {open ? (
        <div className="ui-enter pb-2">
          <SearchFilters {...filters} />
        </div>
      ) : null}
      <div className="flex items-center gap-2">
        <SearchField
          ref={inputRef}
          size="round"
          // Escape closes the search; in a search input it would only empty the field.
          type="text"
          enterKeyHint="search"
          value={query}
          // The API refuses a longer search.
          maxLength={CONVERSATION_SEARCH_MAX_CHARS}
          label={t('sidebar.search')}
          onFocus={onOpen}
          onChange={onQueryChange}
          onKeyDown={(event) => {
            if (isComposingText(event.nativeEvent)) return;
            // The results are over the keyboard, which leaves the rest of them room.
            if (event.key === 'Enter') event.currentTarget.blur();
            else onInputKeyDown(event);
          }}
          className="flex-1"
        />
        {open ? (
          <button
            type="button"
            onClick={close}
            aria-label={t('sidebar.closeSearch')}
            className={`${ROUND} border border-border-strong text-foreground`}
          >
            <CloseIcon size={20} />
          </button>
        ) : (
          <Link
            ref={newTask}
            href="/"
            // In full, page and all, so the tap does not wait for the server.
            prefetch
            onNavigate={() => returnToPage('/')}
            aria-label={t('sidebar.newTask')}
            aria-current={atNewTask ? 'page' : undefined}
            className={`${buttonClass('primary')} ${ROUND} p-0`}
          >
            <PencilIcon size={20} />
          </Link>
        )}
      </div>
    </div>
  );
}
