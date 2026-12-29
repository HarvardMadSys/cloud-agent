'use client';

import Link from 'next/link';
import { useRef, useState } from 'react';

import { useLocale } from '@/components/providers/LocaleProvider';
import { SearchField } from '@/components/ui/SearchField';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

import { searchSettingsItems, type SettingsSearchItem } from './settingsSearchIndex';
import { isComposingText } from '@/lib/keyboardShortcuts';

function Result({
  item,
  lang,
  onOpen,
}: {
  item: SettingsSearchItem;
  lang?: string;
  onOpen: () => void;
}) {
  const open = {
    'aria-label': item.opens ?? `Open ${item.label} in ${item.section}`,
    lang,
    onClick: onOpen,
    className:
      'ui-focus-ring block w-full px-4 py-3 text-left transition-colors hover:bg-surface-hover',
  };
  const words = (
    <>
      <span
        lang={item.lang}
        className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1"
      >
        <span className="text-sm font-medium text-foreground">{item.label}</span>
        <span className="text-xs text-secondary">{item.section}</span>
      </span>
      {item.description && (
        <span lang={item.lang} className="mt-0.5 block text-xs leading-5 text-secondary">
          {item.description}
        </span>
      )}
    </>
  );
  return item.href === undefined ? (
    <button type="button" {...open}>
      {words}
    </button>
  ) : (
    <Link href={item.href} prefetch={false} {...open}>
      {words}
    </Link>
  );
}

export function SettingsSearch({
  items,
  loading,
  onInteract,
  onSelect,
}: {
  items: SettingsSearchItem[];
  loading: boolean;
  onInteract: () => void;
  /** Not for a result with an address of its own, which is a link. */
  onSelect: (item: SettingsSearchItem) => void;
}) {
  const [query, setQuery] = useState('');
  // An item that names itself does so in the interface's language, which the page around the
  // results need not be in.
  const ownLang = LOCALE_HTML_LANG[useLocale().locale];
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const searching = query.trim() !== '';
  const results = searchSettingsItems(items, query);
  const select = (item: SettingsSearchItem) => {
    setQuery('');
    if (item.href === undefined) onSelect(item);
  };

  return (
    <div className="relative w-80 max-[480px]:w-full">
      <div className="flex items-center gap-2">
        <SearchField
          ref={input}
          label="Search settings"
          value={query}
          onFocus={onInteract}
          onChange={(next) => {
            onInteract();
            setQuery(next);
          }}
          onKeyDown={(event) => {
            if (isComposingText(event.nativeEvent)) return;
            if (event.key === 'Escape') {
              event.preventDefault();
              onInteract();
              setQuery('');
            } else if (event.key === 'Enter' && results.length > 0) {
              event.preventDefault();
              list.current?.querySelector<HTMLElement>('a, button')?.click();
            }
          }}
          aria-describedby="admin-settings-search-help"
          aria-controls={searching ? 'admin-settings-search-results' : undefined}
          autoComplete="off"
          className="flex-1"
        />
        {query && (
          <button
            type="button"
            onClick={() => {
              onInteract();
              setQuery('');
              input.current?.focus();
            }}
            className="ui-button ui-button-secondary shrink-0"
          >
            Clear search
          </button>
        )}
      </div>
      <p id="admin-settings-search-help" className="sr-only">
        Find settings by name, description or configuration key, across all sections. Select a
        result to open its setting.
      </p>
      {searching && (
        <div
          id="admin-settings-search-results"
          role="region"
          aria-label="Settings search results"
          className="absolute right-0 top-full z-30 mt-2 w-full overflow-hidden rounded-xl border border-border bg-surface-raised shadow-card sm:w-[28rem]"
        >
          <p
            role="status"
            className="border-b border-border px-4 py-2.5 text-xs leading-5 text-muted"
          >
            {results.length > 0
              ? `${results.length} ${results.length === 1 ? 'setting' : 'settings'} found.${loading ? ' Loading more settings…' : ''}`
              : loading
                ? 'Loading settings…'
                : 'No settings found. Try another name or configuration key.'}
          </p>
          {results.length > 0 && (
            <ul ref={list} className="max-h-80 overflow-y-auto divide-y divide-border">
              {results.map((item) => (
                <li key={item.id}>
                  <Result
                    item={item}
                    lang={item.opens ? ownLang : undefined}
                    onOpen={() => select(item)}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
