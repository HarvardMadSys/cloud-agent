'use client';

import Link from 'next/link';
import { useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { NamedProjectApi } from '@/lib/api/projects';
import { namedProjectKey, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { splitRepository, TemporaryMark } from './RepositoryLabel';
import {
  MENU_EMPTY_START,
  MENU_FOOTER,
  MENU_FOOTER_ACTION,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_SELECTED,
  MENU_SCROLL,
  MENU_SURFACE,
} from '@/components/ui/menuStyles';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { CheckIcon, GitHubMark, PlusIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { MultiRepoProjectMark } from '../projects/ProjectIcons';
import { useComposerPlacement } from './composerFrame';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { moveFocusAmong } from '@/components/ui/listKeys';

/** Wide enough for `owner/name` on a row and the footer's actions on one line. */
const PANEL_PLACEMENT = { width: 560, maxHeight: 448 } as const;

function filterNamedProjects(
  projects: readonly NamedProjectApi[],
  needle: string,
): NamedProjectApi[] {
  if (!needle) return [...projects];
  return projects.filter(
    (project) =>
      project.name.toLocaleLowerCase().includes(needle) ||
      project.repositories.some((item) => item.repo.toLocaleLowerCase().includes(needle)),
  );
}

function firstMatchKey(
  needle: string,
  projectMatches: NamedProjectApi[],
  matches: string[],
  showTemporary: boolean,
): string | undefined {
  if (!needle) return TEMPORARY_WORKSPACE;
  if (projectMatches[0]) return namedProjectKey(projectMatches[0].id);
  if (matches[0]) return matches[0];
  return showTemporary ? TEMPORARY_WORKSPACE : undefined;
}

function resolvePickerSearch(
  sorted: string[],
  namedProjects: readonly NamedProjectApi[],
  disconnected: boolean,
  query: string,
  temporaryName: string,
) {
  const needle = query.trim().toLocaleLowerCase();
  const matches = needle
    ? sorted.filter((repo) => repo.toLocaleLowerCase().includes(needle))
    : sorted;
  const projectMatches = disconnected ? [] : filterNamedProjects(namedProjects, needle);
  const showTemporary = !needle || temporaryName.toLocaleLowerCase().includes(needle);
  const first = firstMatchKey(needle, projectMatches, matches, showTemporary);
  const emptyList = projectMatches.length === 0 && matches.length === 0;
  const nothingToChoose = needle ? emptyList && !showTemporary : emptyList && !disconnected;
  return { needle, matches, projectMatches, showTemporary, first, nothingToChoose };
}

function RepositoryPickerFooter({
  disconnected,
  onConnect,
  onConfigure,
  onCreate,
  onCreateProject,
  createDisabled,
  onRefresh,
  refreshing,
  onClose,
  onDismiss,
}: {
  disconnected: boolean;
  onConnect?: () => void;
  onConfigure?: () => void;
  onCreate: () => void;
  onCreateProject?: () => void;
  createDisabled: boolean;
  onRefresh: () => void;
  refreshing: boolean;
  onClose: () => void;
  onDismiss: () => void;
}) {
  const t = useT();
  if (disconnected) {
    if (!onConnect) return null;
    return (
      <div className={MENU_FOOTER}>
        <button
          type="button"
          onClick={() => {
            onDismiss();
            onConnect();
          }}
          className={MENU_FOOTER_ACTION}
        >
          <GitHubMark />
          <span className="truncate">{t('temporaryWorkspace.connect')}</span>
        </button>
      </div>
    );
  }
  const configure = (
    <>
      <PlusIcon />
      <span className="truncate">{t('composer.repositoryConfigure')}</span>
    </>
  );
  return (
    <>
      {/* No padding above or below: on a phone the list needs the room. */}
      <div className="shrink-0 border-t border-border px-1.5">
        {onCreateProject ? (
          <button
            type="button"
            disabled={createDisabled}
            onClick={() => {
              onClose();
              onCreateProject();
            }}
            className={`${MENU_ROW} font-medium`}
          >
            <span aria-hidden="true" className="w-4 text-center">
              +
            </span>
            {t('projects.createAction')}
          </button>
        ) : null}
        <button
          type="button"
          disabled={createDisabled}
          onClick={() => {
            onClose();
            onCreate();
          }}
          className={`${MENU_ROW} font-medium`}
        >
          <span aria-hidden="true" className="w-4 text-center">
            +
          </span>
          {t('repositoryCreate.title')}
        </button>
      </div>
      <div className={MENU_FOOTER}>
        <a
          href="https://github.com/new"
          target="_blank"
          rel="noreferrer"
          className={MENU_FOOTER_ACTION}
        >
          <GitHubMark />
          <span className="truncate">{t('composer.repositoryCreate')}</span>
          <span aria-hidden="true" className="shrink-0">
            ↗
          </span>{' '}
          <span className="sr-only">{t('common.opensInNewTab')}</span>
        </a>
        {onConfigure ? (
          <button
            type="button"
            onClick={() => {
              onDismiss();
              onConfigure();
            }}
            className={MENU_FOOTER_ACTION}
          >
            {configure}
          </button>
        ) : (
          <Link href="/settings/integrations" className={MENU_FOOTER_ACTION}>
            {configure}
          </Link>
        )}
        <button
          type="button"
          onClick={onRefresh}
          aria-disabled={refreshing}
          className={`${MENU_FOOTER_ACTION} ui-button-held flex-none`}
        >
          {refreshing ? t('composer.repositoryRefreshing') : t('composer.repositoryRefresh')}
        </button>
      </div>
    </>
  );
}

function NamedProjectsSection({
  projects,
  showRepoHeading,
  value,
  onChoose,
}: {
  projects: NamedProjectApi[];
  showRepoHeading: boolean;
  value: string;
  onChoose: (key: string) => void;
}) {
  if (projects.length === 0) return null;
  return (
    <>
      {projects.map((project) => {
        const key = namedProjectKey(project.id);
        const selected = value === key;
        const summary = project.repositories.map((item) => item.repo).join(', ');
        return (
          <button
            key={key}
            type="button"
            data-repository-option
            aria-label={project.name}
            aria-current={selected ? 'true' : undefined}
            title={summary ? `${project.name} (${summary})` : project.name}
            onClick={() => onChoose(key)}
            className={selected ? MENU_ROW_SELECTED : MENU_ROW}
          >
            <MultiRepoProjectMark className="h-4 w-4 shrink-0 text-muted" />
            <span className="min-w-0 flex-1">
              <span className="block truncate">{project.name}</span>
              {summary ? (
                <span className="block truncate text-[12px] font-normal leading-4 text-secondary">
                  {summary}
                </span>
              ) : null}
            </span>
            {selected ? <CheckIcon className="text-accent" /> : null}
          </button>
        );
      })}
      {showRepoHeading ? <div role="separator" className="my-1 border-t border-border" /> : null}
    </>
  );
}

/** Under the repositories: why there are none, and why some may be missing. */
function ListNotes({
  query,
  empty,
  note,
}: {
  query: string;
  empty: boolean;
  note: TranslationKey | null;
}) {
  const t = useT();
  const notes = [
    empty && query ? t('composer.repositoryNoMatch', { query }) : null,
    empty && !query && !note ? t('composer.repositoryMissing') : null,
    note && t(note),
  ];
  return notes.map((note) =>
    note ? (
      <p key={note} className={`${MENU_EMPTY_START} !py-3 leading-relaxed`}>
        {note}
      </p>
    ) : null,
  );
}

export interface RepositoryPanelProps {
  repos: string[];
  note?: TranslationKey | null;
  namedProjects?: NamedProjectApi[];
  value: string;
  onChange: (repo: string) => void;
  onOpenChange: (open: boolean) => void;
  onRefresh: () => void;
  refreshing: boolean;
  /** Go straight to GitHub to add repositories; without it, the Integrations page. */
  onConfigure?: () => void;
  onCreate: () => void;
  onCreateProject?: () => void;
  createDisabled: boolean;
  /** Where focus goes after a choice; the trigger by default. */
  returnFocusTo?: RefObject<HTMLElement>;
  /** GitHub is not connected: the footer offers the connection where there is one to make. */
  disconnected: boolean;
  onConnect?: () => void;
  trigger: RefObject<HTMLButtonElement>;
  panel: RefObject<HTMLDivElement>;
  id: string;
}

export function RepositoryPanel({
  trigger,
  panel,
  id,
  repos,
  note = null,
  namedProjects = [],
  value,
  onChange,
  onOpenChange,
  onRefresh,
  refreshing,
  onConfigure,
  onCreate,
  onCreateProject,
  createDisabled,
  returnFocusTo,
  disconnected,
  onConnect,
}: RepositoryPanelProps) {
  const t = useT();
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  // Placed before the search field takes focus below: a hidden panel cannot.
  const menuStyle = useAnchoredPopover(true, trigger, panel, useComposerPlacement(PANEL_PLACEMENT));
  // Case-insensitive, so `alice/…` does not sort after every `Zeta-Org/…`.
  const sorted = useMemo(
    () =>
      [...new Set(repos)].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })),
    [repos],
  );
  const temporaryLabel = t('temporaryWorkspace.option');
  const { needle, matches, projectMatches, showTemporary, first, nothingToChoose } =
    resolvePickerSearch(sorted, namedProjects, disconnected, query, t('temporaryWorkspace.name'));

  useLayoutEffect(() => {
    search.current?.focus();
  }, []);

  function close() {
    onOpenChange(false);
    trigger.current?.focus();
  }

  function choose(repo: string) {
    onChange(repo);
    onOpenChange(false);
    (returnFocusTo?.current ?? trigger.current)?.focus();
  }

  const temporary = value === TEMPORARY_WORKSPACE;
  const rowClass = (chosen: boolean) => (chosen ? MENU_ROW_SELECTED : MENU_ROW);
  const temporaryRow = showTemporary ? (
    <button
      type="button"
      data-repository-option
      aria-label={temporaryLabel}
      aria-current={temporary ? 'true' : undefined}
      title={t('temporaryWorkspace.optionHint')}
      onClick={() => choose(TEMPORARY_WORKSPACE)}
      className={rowClass(temporary)}
    >
      <TemporaryMark className="h-4 w-4 shrink-0 text-muted" />
      <span className="min-w-0 flex-1">
        <span className="block truncate">{temporaryLabel}</span>
        <span className="block text-[12px] font-normal leading-4 text-secondary">
          {t('temporaryWorkspace.optionHint')}
        </span>
      </span>
      {temporary ? <CheckIcon className="text-accent" /> : null}
    </button>
  ) : null;

  return (
    <div
      ref={panel}
      id={id}
      role="dialog"
      aria-label={t('composer.repository')}
      tabIndex={-1}
      className={`${MENU_SURFACE} ${MENU_POSITIONED} outline-none`}
      style={menuStyle}
      onKeyDown={(event) =>
        moveFocusAmong(
          event,
          event.currentTarget.querySelectorAll<HTMLElement>('[data-repository-option]'),
          { field: search.current },
        )
      }
    >
      <SearchField
        ref={search}
        size="menu"
        value={query}
        onChange={setQuery}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' || isComposingText(event.nativeEvent)) return;
          event.preventDefault();
          if (first) choose(first);
        }}
        label={t('composer.repositorySearch')}
      />
      <div className={`${MENU_SCROLL} border-t border-border pt-1`}>
        {needle ? null : temporaryRow}
        <NamedProjectsSection
          projects={projectMatches}
          showRepoHeading={matches.length > 0}
          value={value}
          onChoose={choose}
        />
        {matches.map((repo) => {
          const [repoOwner, repoName] = splitRepository(repo);
          return (
            <button
              key={repo}
              type="button"
              data-repository-option
              aria-label={repo}
              aria-current={repo === value ? 'true' : undefined}
              title={repo}
              onClick={() => choose(repo)}
              className={rowClass(repo === value)}
            >
              <GitHubMark className="text-muted" />
              <span className="min-w-0 flex-1 truncate">
                <span className="text-secondary">{repoOwner}</span>
                {repoName}
              </span>
              {repo === value ? <CheckIcon className="text-accent" /> : null}
            </button>
          );
        })}
        {needle ? temporaryRow : null}
        <ListNotes query={query.trim()} empty={nothingToChoose} note={note} />
      </div>
      <RepositoryPickerFooter
        disconnected={disconnected}
        onConnect={onConnect}
        onConfigure={onConfigure}
        onCreate={onCreate}
        onCreateProject={onCreateProject}
        createDisabled={createDisabled}
        onRefresh={onRefresh}
        refreshing={refreshing}
        onClose={close}
        onDismiss={() => onOpenChange(false)}
      />
    </div>
  );
}
