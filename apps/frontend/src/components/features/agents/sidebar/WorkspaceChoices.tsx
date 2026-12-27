'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_EMPTY,
  menuRowClass,
  MENU_FOOTER_ACTION_ACCENT,
  MENU_ROW,
  MENU_SCROLL,
} from '@/components/ui/menuStyles';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { CheckIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { reposIncomplete } from '../composer/repositoryChoice';

/** Under the repositories: why there are none, or that some may be missing. */
function ListNote({
  config,
  empty,
  reading,
  onRetry,
}: {
  config: AgentConfigApi;
  empty: boolean;
  reading: boolean;
  onRetry: () => void;
}) {
  const t = useT();
  if (reposIncomplete(config)) {
    return (
      <RetryNotice
        layout="inline"
        tone="quiet"
        className={MENU_EMPTY}
        message={t('connect.titleUnreachable')}
        onRetry={onRetry}
        busy={reading}
      />
    );
  }
  if (config.github_connected && !empty) return null;
  return (
    <p className={`${MENU_EMPTY} !py-3`}>
      {t(config.github_connected ? 'sidebar.noRepositories' : 'temporaryWorkspace.connect')}
    </p>
  );
}

/** What the New project panel holds: the account's repositories, read as it opens, and a search. */
export function WorkspaceChoices({
  existing,
  onSelect,
  onCreate,
  onClose,
}: {
  existing: string[];
  onSelect: (repo: string) => void;
  onCreate: () => void;
  onClose: () => void;
}) {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const [retry, setRetry] = useState(0);
  const [reading, setReading] = useState(false);
  const [{ config, error }, setData] = useState<{ config?: AgentConfigApi; error?: Message }>({});
  useEffect(() => {
    let cancelled = false;
    setData((shown) => ({ ...shown, error: undefined }));
    setReading(true);
    getAgentConfig()
      .then((config) => {
        if (!cancelled) setData({ config });
      })
      .catch((cause: unknown) => {
        if (!cancelled) setData({ error: failure(cause, 'composer.loadConfigFailed') });
      })
      .finally(() => {
        if (!cancelled) setReading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [retry]);
  useEffect(() => input.current?.focus(), []);
  // A Retry goes once it is not needed, and took the focus with it.
  useEffect(() => {
    if (document.activeElement === document.body) input.current?.focus();
  }, [config, error]);
  const matches = [...new Set(config?.repos ?? [])].filter((repo) =>
    repo.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()),
  );
  return (
    <>
      <SearchField
        ref={input}
        size="menu"
        type="text"
        value={query}
        label={t('sidebar.searchRepositories')}
        onChange={setQuery}
      />
      <div className={`${MENU_SCROLL} border-t border-border pt-1`}>
        {!config && error === undefined && (
          <p role="status" className={MENU_EMPTY}>
            {t('common.loading')}
          </p>
        )}
        {error !== undefined && (
          <RetryNotice
            layout="inline"
            className={MENU_EMPTY}
            message={say(t, error)}
            onRetry={() => setRetry((v) => v + 1)}
          />
        )}
        {config?.github_connected &&
          matches.map((repo) => (
            <button
              key={repo}
              type="button"
              data-workspace-option
              title={repo}
              aria-label={
                existing.includes(repo) ? `${repo} · ${t('sidebar.workspaceAdded')}` : repo
              }
              className={MENU_ROW}
              onClick={() => {
                onSelect(repo);
                onClose();
              }}
            >
              <span className="truncate">{repo}</span>
              {existing.includes(repo) && <CheckIcon />}
            </button>
          ))}
        {config && (
          <ListNote
            config={config}
            empty={!matches.length}
            reading={reading}
            onRetry={() => setRetry((v) => v + 1)}
          />
        )}
      </div>
      {config && (
        <div className="shrink-0 border-t border-border p-1.5">
          <Link
            href="/settings/integrations"
            onClick={onClose}
            className={MENU_FOOTER_ACTION_ACCENT}
          >
            {t('sidebar.manageRepositories')}
          </Link>
          {config.github_connected && (
            <button
              type="button"
              onClick={onCreate}
              className={`${menuRowClass({ accent: true })} font-medium`}
            >
              {t('repositoryCreate.title')}
            </button>
          )}
        </div>
      )}
    </>
  );
}
