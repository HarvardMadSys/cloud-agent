'use client';

import { useEffect, useState, type ReactNode, useId } from 'react';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import { SearchField } from '@/components/ui/SearchField';
import { McpImportStep } from './McpImportStep';
import { McpServerIcon } from './McpServerIcon';
import {
  listMcpCatalog,
  type McpCatalogApi,
  type McpCatalogEntryApi,
  type McpConnectionApi,
} from '@/lib/api/mcp';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { useLocale, useT } from '@/components/providers';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';
import '@/lib/i18n/dictionaries/mcpAdd';
import '@/lib/i18n/dictionaries/mcpServers';

const BUTTON = 'ui-button ui-button-secondary text-[13px]';

type DirectoryView = 'recommended' | 'all';

const VIEWS: { value: DirectoryView; label: TranslationKey }[] = [
  { value: 'recommended', label: 'mcpAdd.directory.recommended' },
  { value: 'all', label: 'mcpAdd.directory.all' },
];

function DirectoryViews({
  view,
  searching,
  disabled,
  onChange,
}: {
  view: DirectoryView;
  searching: boolean;
  disabled: boolean;
  onChange: (view: DirectoryView) => void;
}) {
  const t = useT();
  return (
    <div className="mb-3">
      <SegmentedControl
        kind="pressed"
        label={t('mcpAdd.directory.view')}
        items={VIEWS.map((item) => ({ ...item, label: t(item.label), disabled }))}
        // A search reads the whole directory, so neither view is on.
        value={searching ? '' : view}
        onChange={onChange}
      />
    </div>
  );
}

function DirectoryCount({ data, searching }: { data: McpCatalogApi | null; searching: boolean }) {
  const { locale, t } = useLocale();
  const count = data?.total.toLocaleString(LOCALE_HTML_LANG[locale]) ?? '';
  return (
    <p className="mb-3 text-xs text-secondary">
      {t(searching ? 'mcpAdd.directory.matching' : 'mcpAdd.directory.total', { count })}
    </p>
  );
}

/** Search synced public metadata, then review a configuration before adding it. */
export function McpCatalogBrowser({
  fallback,
  disabled = false,
  onAdded,
  onBusyChange,
}: {
  fallback: ReactNode;
  disabled?: boolean;
  onAdded: (connections: McpConnectionApi[]) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const t = useT();
  const [query, setQuery] = useState('');
  const searchId = useId();
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState<McpCatalogApi | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState<McpCatalogEntryApi | null>(null);
  const [option, setOption] = useState(0);
  const [busy, setBusy] = useState(false);
  const [useToken, setUseToken] = useState(false);
  const [view, setView] = useState<DirectoryView>('recommended');
  const recommended = !query.trim() && view === 'recommended';

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(false);
    const timer = setTimeout(
      () => {
        void listMcpCatalog(query.trim(), offset, recommended)
          .then((response) => {
            if (!cancelled) setData(response);
          })
          .catch(() => {
            if (!cancelled) setError(true);
          })
          .finally(() => {
            if (!cancelled) setLoading(false);
          });
      },
      query ? 250 : 0,
    );
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query, offset, retry, recommended]);

  const blocked = busy || disabled;

  function changeBusy(value: boolean) {
    setBusy(value);
    onBusyChange(value);
  }

  if (selected) {
    const configuration = selected.configurations[option];
    const config = configuration ? JSON.parse(configuration.json) : null;
    const server = config
      ? (Object.values(config.mcpServers)[0] as { url?: string; headers?: Record<string, string> })
      : null;
    const canUseToken = Boolean(server?.url && !server.headers);
    if (canUseToken && useToken && server)
      server.headers = { Authorization: 'Bearer ${env:MCP_TOKEN}' };
    const configText =
      canUseToken && useToken ? JSON.stringify(config, null, 2) : configuration?.json;
    return (
      <div>
        <button
          type="button"
          disabled={blocked}
          onClick={() => setSelected(null)}
          className={BUTTON}
        >
          {t('mcpAdd.directory.back')}
        </button>
        <h3 className="mt-4 flex items-center gap-3 text-base font-semibold text-gray-900 dark:text-gray-100">
          <McpServerIcon name={selected.name} label={selected.label} iconUrl={selected.icon_url} />
          <span>{selected.label}</span>
        </h3>
        <p className="mt-1 break-all text-xs text-secondary">{selected.name}</p>
        <p className="mt-2 text-sm text-gray-600 dark:text-gray-400">{selected.description}</p>
        <a
          href={`https://registry.modelcontextprotocol.io/?q=${encodeURIComponent(selected.name)}`}
          target="_blank"
          rel="noreferrer"
          className="mt-2 mr-4 inline-block text-xs text-blue-600 dark:text-blue-400"
        >
          {t('mcpAdd.directory.registry')} ↗
        </a>
        {selected.website_url ? (
          <a
            href={selected.website_url}
            target="_blank"
            rel="noreferrer"
            className="mt-2 inline-block text-xs text-blue-600 dark:text-blue-400"
          >
            {t('mcpAdd.directory.documentation')} ↗
          </a>
        ) : null}
        {selected.configurations.length > 1 ? (
          <FormField label={t('mcpAdd.directory.method')} className="mt-4">
            <Select
              aria-label={t('mcpAdd.directory.method')}
              value={String(option)}
              disabled={blocked}
              onValueChange={(next) => {
                setOption(Number(next));
                setUseToken(false);
              }}
              className="ui-input w-full"
              options={selected.configurations.map((item, index) => ({
                value: String(index),
                label: item.label,
              }))}
            />
          </FormField>
        ) : null}
        {canUseToken ? (
          <FormField label={t('mcpAdd.directory.authentication')} className="mt-4">
            <Select
              aria-label={t('mcpAdd.directory.authentication')}
              value={useToken ? 'token' : 'auto'}
              disabled={blocked}
              onValueChange={(next) => setUseToken(next === 'token')}
              className="ui-input w-full"
              options={[
                { value: 'auto', label: t('mcpAdd.directory.detect') },
                { value: 'token', label: t('mcpAdd.directory.bearer') },
              ]}
            />
          </FormField>
        ) : null}
        {configuration ? (
          <div className="mt-4">
            <p className="mb-3 text-xs text-secondary">
              {t('mcpAdd.directory.version', { version: selected.version })}
            </p>
            <McpImportStep
              key={`${selected.name}:${option}:${useToken}`}
              initialText={configText}
              onAdded={onAdded}
              onBusyChange={changeBusy}
            />
          </div>
        ) : (
          <p className="mt-4 text-sm text-gray-600 dark:text-gray-400">
            {t('mcpAdd.directory.moreSetup')}
          </p>
        )}
      </div>
    );
  }

  const available = Boolean(data?.synced_at);
  return (
    <div>
      <label
        htmlFor={searchId}
        className="mb-2 block text-xs font-medium text-gray-700 dark:text-gray-300"
      >
        {t('mcpAdd.directory.search')}
      </label>
      <SearchField
        id={searchId}
        size="lg"
        label={t('mcpAdd.directory.search')}
        disabled={blocked}
        value={query}
        maxLength={200}
        onChange={(next) => {
          setQuery(next);
          setOffset(0);
        }}
        placeholder={t('mcpAdd.directory.searchHint')}
      />
      <div className="mb-4 mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-secondary">
        <a
          href="https://registry.modelcontextprotocol.io/"
          target="_blank"
          rel="noreferrer"
          className="hover:underline"
        >
          {t('mcpAdd.directory.official')} ↗
        </a>
      </div>
      <DirectoryViews
        view={view}
        searching={Boolean(query.trim())}
        disabled={blocked}
        onChange={(next) => {
          setView(next);
          setQuery('');
          setOffset(0);
        }}
      />
      {data?.stale && available ? (
        <p role="status" className="mb-3 text-xs text-amber-700 dark:text-amber-300">
          {t('mcpAdd.directory.stale')}
        </p>
      ) : null}
      {loading ? (
        <LoadingLine className="py-4 text-sm">{t('mcpServers.loading')}</LoadingLine>
      ) : error || !available ? (
        <div>
          <div
            role="status"
            className="mb-4 flex items-center justify-between gap-3 text-xs text-secondary"
          >
            <span>{t(error ? 'mcpAdd.directory.unavailable' : 'mcpAdd.directory.waiting')}</span>
            <button type="button" className={BUTTON} onClick={() => setRetry((value) => value + 1)}>
              {t('mcpAdd.directory.retry')}
            </button>
          </div>
          {fallback}
        </div>
      ) : (
        <>
          {recommended ? null : <DirectoryCount data={data} searching={Boolean(query.trim())} />}
          <div className="grid gap-3 sm:grid-cols-2">
            {data?.entries.map((entry) => (
              <button
                type="button"
                key={entry.name}
                aria-label={entry.label}
                onClick={() => {
                  setSelected(entry);
                  setOption(0);
                  setUseToken(false);
                }}
                className="flex min-w-0 flex-col items-start rounded-xl border border-gray-200 p-4 text-left hover:bg-gray-50 dark:border-white/10 dark:hover:bg-white/5"
              >
                <span className="flex items-center gap-3 text-sm font-semibold text-gray-900 dark:text-gray-100">
                  <McpServerIcon name={entry.name} label={entry.label} iconUrl={entry.icon_url} />
                  <span>{entry.label}</span>
                </span>
                <span className="mt-1 block break-all text-[12px] text-secondary">
                  {entry.name}
                </span>
                <span className="mt-2 line-clamp-2 text-xs leading-5 text-secondary">
                  {entry.description}
                </span>
                {!entry.configurations.length ? (
                  <span className="mt-2 block text-[12px] text-gray-500 dark:text-gray-400">
                    {t('mcpAdd.directory.needsSetup')}
                  </span>
                ) : null}
              </button>
            ))}
          </div>
          {!data?.entries.length ? (
            <p className="py-4 text-sm text-secondary">
              {t(recommended ? 'mcpAdd.directory.noRecommended' : 'mcpAdd.directory.noMatch')}
            </p>
          ) : null}
          {offset > 0 || data?.next_offset != null ? (
            <div className="mt-4 flex justify-between gap-3">
              <button
                type="button"
                className={BUTTON}
                disabled={!offset || blocked}
                onClick={() => setOffset(Math.max(0, offset - 24))}
              >
                {t('mcpAdd.directory.previous')}
              </button>
              <button
                type="button"
                className={BUTTON}
                disabled={data?.next_offset == null || blocked}
                onClick={() => setOffset(data?.next_offset ?? 0)}
              >
                {t('mcpAdd.directory.next')}
              </button>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
