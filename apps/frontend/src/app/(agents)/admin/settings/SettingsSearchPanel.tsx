'use client';

import { useRef, useState } from 'react';

import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

import { searchSettingsItems, type SettingsSearchItem } from './settingsSearchIndex';

export function SettingsSearch({
  items,
  loading,
  onInteract,
  onSelect,
}: {
  items: SettingsSearchItem[];
  loading: boolean;
  onInteract: () => void;
  onSelect: (item: SettingsSearchItem) => void;
}) {
  const [query, setQuery] = useState('');
  // An item that names itself does so in the interface's language, which the
  // page around the results need not be in.
  const ownLang = LOCALE_HTML_LANG[useLocale().locale];
  const input = useRef<HTMLInputElement>(null);
  const searching = query.trim() !== '';
  const results = searchSettingsItems(items, query);
  const select = (item: SettingsSearchItem) => {
    setQuery('');
    onSelect(item);
  };

  return (
    // At the far end of the page head; its results open under it, over the page.
    <div className="relative w-full sm:w-80 sm:flex-none">
      {/* The box says what it is; its label and help are for screen readers. */}
      <label htmlFor="admin-settings-search" className="sr-only">
        Search settings
      </label>
      <div className="flex items-center gap-2">
        <input
          ref={input}
          id="admin-settings-search"
          type="search"
          value={query}
          onFocus={onInteract}
          onChange={(event) => {
            onInteract();
            setQuery(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing || event.keyCode === 229) return;
            if (event.key === 'Escape') {
              event.preventDefault();
              onInteract();
              setQuery('');
            } else if (event.key === 'Enter' && results.length > 0) {
              event.preventDefault();
              select(results[0]);
            }
          }}
          placeholder="Search settings"
          aria-describedby="admin-settings-search-help"
          aria-controls={searching ? 'admin-settings-search-results' : undefined}
          autoComplete="off"
          className="ui-input min-h-11 min-w-0 flex-1"
        />
        {query && (
          <button
            type="button"
            onClick={() => {
              onInteract();
              setQuery('');
              input.current?.focus();
            }}
            className="ui-button ui-button-secondary min-h-11 shrink-0"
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
            <ul className="max-h-80 overflow-y-auto divide-y divide-border">
              {results.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    aria-label={item.opens ?? `Open ${item.label} in ${item.section}`}
                    lang={item.opens ? ownLang : undefined}
                    onClick={() => select(item)}
                    className="ui-focus-ring w-full px-4 py-3 text-left transition-colors hover:bg-surface-hover"
                  >
                    <span
                      lang={item.lang}
                      className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1"
                    >
                      <span className="text-sm font-medium text-foreground">{item.label}</span>
                      <span className="text-xs text-secondary">{item.section}</span>
                    </span>
                    {item.description && (
                      <span
                        lang={item.lang}
                        className="mt-0.5 block text-xs leading-5 text-secondary"
                      >
                        {item.description}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
