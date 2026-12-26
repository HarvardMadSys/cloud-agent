'use client';

import { useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import { EmptyState } from '@/components/ui/EmptyState';
import { FormField } from '@/components/ui/FormField';
import { IconButton } from '@/components/ui/IconButton';
import { SearchField } from '@/components/ui/SearchField';
import { CheckIcon, CloseIcon, GitHubMark } from '@/components/ui/icons';
import { ErrorText } from '@/components/ui/ErrorText';
import {
  MAX_REPOS_PER_PROJECT,
  type ProjectRepoDraft,
  type ResolvedProjectMount,
} from './projectMounts';

export function ProjectRepositoriesTab({
  name,
  onNameChange,
  availableRepos,
  entries,
  resolved,
  isEdit,
  busy,
  onToggleRepo,
  onCustomMountChange,
}: {
  name: string;
  onNameChange: (next: string) => void;
  availableRepos: string[];
  entries: ProjectRepoDraft[];
  resolved: ResolvedProjectMount[];
  isEdit: boolean;
  busy: boolean;
  onToggleRepo: (repo: string) => void;
  onCustomMountChange: (repo: string, mount: string) => void;
}) {
  const t = useT();
  const [query, setQuery] = useState('');
  const selectedSet = useMemo(
    () => new Set(entries.map((item) => item.repo.toLowerCase())),
    [entries],
  );
  const allKnownRepos = useMemo(() => {
    const merged = new Set([...availableRepos, ...entries.map((item) => item.repo)]);
    return [...merged].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
  }, [availableRepos, entries]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return needle
      ? allKnownRepos.filter((repo) => repo.toLocaleLowerCase().includes(needle))
      : allKnownRepos;
  }, [allKnownRepos, query]);
  const atLimit = entries.length >= MAX_REPOS_PER_PROJECT;

  return (
    <div className="space-y-4">
      <FormField label={t('projects.nameLabel')}>
        <input
          data-project-name
          type="text"
          value={name}
          onChange={(event) => onNameChange(event.target.value)}
          placeholder={t('projects.namePlaceholder')}
          maxLength={80}
          disabled={busy}
          autoComplete="off"
          className="ui-input w-full"
        />
      </FormField>

      {isEdit ? (
        <p className="rounded-lg bg-surface-muted px-3 py-2 text-xs leading-5 text-secondary">
          {t('projects.frozenNotice')}
        </p>
      ) : null}

      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs font-medium text-secondary">
          <span>{t('projects.availableLabel')}</span>
          {atLimit ? <span>{t('projects.reposLimit', { max: MAX_REPOS_PER_PROJECT })}</span> : null}
        </div>
        <div className="overflow-hidden rounded-lg border border-border">
          <div className="border-b border-border p-1.5">
            <SearchField
              size="menu"
              value={query}
              onChange={setQuery}
              label={t('projects.searchAvailable')}
            />
          </div>
          <div className="max-h-44 overflow-y-auto p-1">
            {filtered.length === 0 ? (
              <p className="px-3 py-3 text-xs text-secondary">{t('sidebar.noRepositories')}</p>
            ) : (
              filtered.map((repo) => {
                const chosen = selectedSet.has(repo.toLowerCase());
                const disabled = busy || (!chosen && atLimit);
                return (
                  <button
                    key={repo}
                    type="button"
                    disabled={disabled}
                    aria-current={chosen ? 'true' : undefined}
                    onClick={() => onToggleRepo(repo)}
                    className={`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-surface-hover disabled:opacity-50 ${
                      chosen ? 'bg-surface-hover font-medium text-foreground' : 'text-foreground'
                    }`}
                  >
                    <GitHubMark className="h-3.5 w-3.5 shrink-0 text-muted" />
                    <span className="min-w-0 flex-1 truncate">{repo}</span>
                    {chosen ? <CheckIcon className="text-accent" /> : null}
                  </button>
                );
              })
            )}
          </div>
        </div>
      </div>

      <div className="space-y-2">
        <p className="text-xs font-medium text-secondary">
          {t('projects.selectedLabel', { count: resolved.length, max: MAX_REPOS_PER_PROJECT })}
        </p>
        {resolved.length === 0 ? (
          <EmptyState boxed className="py-3 text-xs">
            {t('projects.reposRequired')}
          </EmptyState>
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border">
            {resolved.map((item, idx) => {
              const rawCustom = entries[idx]?.customMount ?? '';
              return (
                <li key={item.repo} className="space-y-1.5 px-3 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
                      {item.repo}
                    </span>
                    <div className="flex items-center gap-1 font-mono text-xs text-secondary">
                      <span>/workspace/</span>
                      <input
                        type="text"
                        aria-label={t('projects.mountPathLabel', { repo: item.repo })}
                        value={rawCustom}
                        placeholder={item.defaultMount}
                        maxLength={140}
                        disabled={busy}
                        onChange={(event) => onCustomMountChange(item.repo, event.target.value)}
                        className="ui-input h-7 w-36 px-2 font-mono text-xs"
                      />
                    </div>
                    <IconButton
                      size="sm"
                      danger
                      disabled={busy}
                      label={t('projects.removeRepo', { repo: item.repo })}
                      onClick={() => onToggleRepo(item.repo)}
                    >
                      <CloseIcon />
                    </IconButton>
                  </div>
                  {item.invalidMount ? (
                    <ErrorText className="text-xs">{t('projects.mountInvalid')}</ErrorText>
                  ) : item.duplicateMount ? (
                    <ErrorText className="text-xs">{t('projects.mountDuplicate')}</ErrorText>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
