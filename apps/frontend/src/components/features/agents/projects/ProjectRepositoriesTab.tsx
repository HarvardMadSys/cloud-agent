'use client';

import Link from 'next/link';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { IconButton } from '@/components/ui/IconButton';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SearchField } from '@/components/ui/SearchField';
import { CheckIcon, CloseIcon, GitHubMark, PlusIcon } from '@/components/ui/icons';
import { moveFocusAmong } from '@/components/ui/listKeys';
import {
  MENU_EMPTY,
  MENU_FOOTER_ACTION_ACCENT,
  MENU_ROW,
  menuRowClass,
} from '@/components/ui/menuStyles';
import { MultiRepoProjectMark } from './ProjectIcons';
import {
  MAX_REPOS_PER_PROJECT,
  type ProjectRepoDraft,
  type ResolvedProjectMount,
} from './projectMounts';

function splitRepoDisplay(repo: string): [string, string] {
  const slash = repo.indexOf('/');
  return slash < 0 ? ['', repo] : [repo.slice(0, slash + 1), repo.slice(slash + 1)];
}

function SelectedRepoRow({
  item,
  rawCustom,
  showMount,
  busy,
  onCustomMountChange,
  onRemove,
}: {
  item: ResolvedProjectMount;
  rawCustom: string;
  showMount: boolean;
  busy: boolean;
  onCustomMountChange: (repo: string, mount: string) => void;
  onRemove: (repo: string) => void;
}) {
  const t = useT();
  const [owner, repoName] = splitRepoDisplay(item.repo);
  return (
    <li className="space-y-1.5 px-3.5 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <MultiRepoProjectMark className="h-4 w-4 shrink-0 text-muted" />
        <span className="min-w-0 flex-1 truncate text-xs" title={item.repo}>
          <span className="text-secondary">{owner}</span>
          <span className="font-medium text-foreground">{repoName}/</span>
        </span>
        {showMount ? (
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
              className="ui-input h-7 w-32 px-2 font-mono text-xs"
            />
          </div>
        ) : null}
        <IconButton
          size="sm"
          disabled={busy}
          label={t('projects.removeRepo', { repo: item.repo })}
          onClick={() => onRemove(item.repo)}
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
}

function InlineRepoPickerFooter({
  githubConnected,
  showManageLink,
  onCreateRepository,
  onCloseDialog,
}: {
  githubConnected: boolean;
  showManageLink: boolean;
  onCreateRepository?: () => void;
  onCloseDialog?: () => void;
}) {
  const t = useT();
  if (!showManageLink && !onCreateRepository) return null;
  return (
    <div className="border-t border-border p-1.5">
      {showManageLink ? (
        <Link
          href="/settings/integrations"
          onClick={onCloseDialog}
          className={MENU_FOOTER_ACTION_ACCENT}
        >
          {t('sidebar.manageRepositories')}
        </Link>
      ) : null}
      {githubConnected && onCreateRepository ? (
        <button
          type="button"
          onClick={onCreateRepository}
          className={`${menuRowClass({ accent: true })} font-medium`}
        >
          {t('repositoryCreate.title')}
        </button>
      ) : null}
    </div>
  );
}

function InlineRepoPicker({
  repos,
  selectedCount,
  existingSingleRepos,
  busy,
  reposLoading,
  reposError,
  onRetryRepos,
  githubConnected,
  showManageLink,
  onCreateRepository,
  onCloseDialog,
  onPick,
  onCollapse,
}: {
  repos: string[];
  selectedCount: number;
  existingSingleRepos: readonly string[];
  busy: boolean;
  reposLoading: boolean;
  reposError: string | null;
  onRetryRepos?: () => void;
  githubConnected: boolean;
  showManageLink: boolean;
  onCreateRepository?: () => void;
  onCloseDialog?: () => void;
  onPick: (repo: string) => void;
  onCollapse: () => void;
}) {
  const t = useT();
  const [query, setQuery] = useState('');
  const searchRef = useRef<HTMLInputElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!reposLoading && !reposError && githubConnected) {
      searchRef.current?.focus();
    }
  }, [reposLoading, reposError, githubConnected]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return needle ? repos.filter((repo) => repo.toLocaleLowerCase().includes(needle)) : repos;
  }, [repos, query]);

  if (reposLoading) {
    return (
      <div className="bg-surface p-3">
        <p role="status" className={MENU_EMPTY}>
          {t('common.loading')}
        </p>
      </div>
    );
  }

  if (reposError) {
    return (
      <div className="bg-surface p-3">
        <RetryNotice
          layout="inline"
          className={MENU_EMPTY}
          message={reposError}
          onRetry={onRetryRepos ?? (() => {})}
        />
      </div>
    );
  }

  if (!githubConnected) {
    return (
      <div className="bg-surface">
        <p className={`${MENU_EMPTY} !py-3`}>{t('temporaryWorkspace.connect')}</p>
        <InlineRepoPickerFooter
          githubConnected={false}
          showManageLink={showManageLink}
          onCloseDialog={onCloseDialog}
        />
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="bg-surface"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && selectedCount > 0) {
          event.preventDefault();
          event.stopPropagation();
          onCollapse();
          return;
        }
        moveFocusAmong(
          event,
          containerRef.current!.querySelectorAll<HTMLElement>('[data-project-repo-option]'),
          { field: searchRef.current },
        );
      }}
    >
      <div className="flex items-center gap-1 border-b border-border p-1.5">
        <div className="min-w-0 flex-1">
          <SearchField
            ref={searchRef}
            size="menu"
            value={query}
            onChange={setQuery}
            label={t('sidebar.searchRepositories')}
          />
        </div>
        {selectedCount > 0 ? (
          <IconButton size="sm" label={t('sidebar.closeWorkspacePicker')} onClick={onCollapse}>
            <CloseIcon />
          </IconButton>
        ) : null}
      </div>
      <div className="max-h-48 overflow-y-auto p-1">
        {filtered.length === 0 ? (
          <p className={`${MENU_EMPTY} !py-3`}>{t('sidebar.noRepositories')}</p>
        ) : (
          filtered.map((repo) => {
            const added = selectedCount === 0 && existingSingleRepos.includes(repo);
            const [owner, repoName] = splitRepoDisplay(repo);
            return (
              <button
                key={repo}
                type="button"
                data-project-repo-option
                disabled={busy}
                title={repo}
                aria-label={added ? `${repo} · ${t('sidebar.workspaceAdded')}` : repo}
                onClick={() => {
                  setQuery('');
                  onPick(repo);
                }}
                className={MENU_ROW}
              >
                <GitHubMark className="h-3.5 w-3.5 shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">
                  <span className="text-secondary">{owner}</span>
                  {repoName}
                </span>
                {added ? <CheckIcon /> : null}
              </button>
            );
          })
        )}
      </div>
      <InlineRepoPickerFooter
        githubConnected={githubConnected}
        showManageLink={showManageLink}
        onCreateRepository={onCreateRepository}
        onCloseDialog={onCloseDialog}
      />
    </div>
  );
}

export function ProjectRepositoriesTab({
  name,
  onNameChange,
  suggestedName,
  availableRepos,
  existingSingleRepos = [],
  entries,
  resolved,
  isEdit,
  busy,
  reposLoading = false,
  reposError = null,
  onRetryRepos,
  githubConnected = true,
  showManageLink = false,
  onCreateRepository,
  onCloseDialog,
  onAddRepo,
  onRemoveRepo,
  onCustomMountChange,
}: {
  name: string;
  onNameChange: (next: string) => void;
  suggestedName: string;
  availableRepos: string[];
  existingSingleRepos?: readonly string[];
  entries: ProjectRepoDraft[];
  resolved: ResolvedProjectMount[];
  isEdit: boolean;
  busy: boolean;
  reposLoading?: boolean;
  reposError?: string | null;
  onRetryRepos?: () => void;
  githubConnected?: boolean;
  showManageLink?: boolean;
  onCreateRepository?: () => void;
  onCloseDialog?: () => void;
  onAddRepo: (repo: string) => void;
  onRemoveRepo: (repo: string) => void;
  onCustomMountChange: (repo: string, mount: string) => void;
}) {
  const t = useT();
  const [pickerOpen, setPickerOpen] = useState(() => !isEdit && entries.length === 0);
  const prevCount = useRef(entries.length);
  useEffect(() => {
    if (entries.length > prevCount.current) setPickerOpen(false);
    prevCount.current = entries.length;
  }, [entries.length]);
  const selectedSet = useMemo(
    () => new Set(entries.map((item) => item.repo.toLowerCase())),
    [entries],
  );
  const unselectedRepos = useMemo(
    () =>
      [...new Set(availableRepos)]
        .filter((repo) => !selectedSet.has(repo.toLowerCase()))
        .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })),
    [availableRepos, selectedSet],
  );
  const atLimit = entries.length >= MAX_REPOS_PER_PROJECT;
  const showMultiDetails = isEdit || resolved.length >= 2 || resolved.some((item) => item.custom);

  return (
    <div className="space-y-4">
      {isEdit ? (
        <p className="rounded-lg bg-surface-muted px-3 py-2 text-xs leading-5 text-secondary">
          {t('projects.frozenNotice')}
        </p>
      ) : null}

      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs font-medium text-secondary">
          <span>{t('projects.selectReposLabel')}</span>
          {atLimit ? (
            <span>{t('projects.reposLimit', { max: MAX_REPOS_PER_PROJECT })}</span>
          ) : showMultiDetails ? (
            <span className="tabular-nums">
              {resolved.length}/{MAX_REPOS_PER_PROJECT}
            </span>
          ) : null}
        </div>
        <div className="overflow-hidden rounded-xl border border-border bg-surface divide-y divide-border">
          {resolved.length > 0 ? (
            <ul className="divide-y divide-border">
              {resolved.map((item, idx) => (
                <SelectedRepoRow
                  key={item.repo}
                  item={item}
                  rawCustom={entries[idx]?.customMount ?? ''}
                  showMount={showMultiDetails}
                  busy={busy}
                  onCustomMountChange={onCustomMountChange}
                  onRemove={onRemoveRepo}
                />
              ))}
            </ul>
          ) : null}
          {!atLimit && pickerOpen ? (
            <InlineRepoPicker
              repos={unselectedRepos}
              selectedCount={resolved.length}
              existingSingleRepos={existingSingleRepos}
              busy={busy}
              reposLoading={reposLoading}
              reposError={reposError}
              onRetryRepos={onRetryRepos}
              githubConnected={githubConnected}
              showManageLink={showManageLink}
              onCreateRepository={onCreateRepository}
              onCloseDialog={onCloseDialog}
              onPick={(repo) => {
                onAddRepo(repo);
                setPickerOpen(false);
              }}
              onCollapse={() => setPickerOpen(false)}
            />
          ) : !atLimit ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => setPickerOpen(true)}
              className="flex w-full items-center justify-center gap-1.5 bg-surface-muted/70 px-3.5 py-2.5 text-xs font-medium text-foreground transition-colors hover:bg-surface-hover disabled:opacity-50"
            >
              <PlusIcon className="h-3.5 w-3.5" />
              <span>{t('projects.addRepo')}</span>
            </button>
          ) : null}
        </div>
      </div>

      {showMultiDetails ? (
        <FormField label={t('projects.nameLabel')}>
          <input
            data-project-name
            type="text"
            value={name}
            onChange={(event) => onNameChange(event.target.value)}
            placeholder={isEdit ? t('projects.namePlaceholder') : suggestedName}
            maxLength={80}
            disabled={busy}
            autoComplete="off"
            className="ui-input w-full"
          />
        </FormField>
      ) : null}
    </div>
  );
}
