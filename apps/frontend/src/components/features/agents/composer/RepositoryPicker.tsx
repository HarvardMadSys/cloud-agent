'use client';

import { PopupChevron } from '@/components/ui/PopupChevron';
import Link from 'next/link';
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import type { NamedProjectApi } from '@/lib/api/projects';
import {
  isNamedProject,
  namedProjectId,
  namedProjectKey,
  TEMPORARY_WORKSPACE,
} from '@/lib/temporaryWorkspace';
import {
  MENU_EMPTY_START,
  MENU_FOOTER,
  MENU_FOOTER_ACTION,
  MENU_HEADING,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_SELECTED,
  MENU_SCROLL,
  MENU_SURFACE,
} from '@/components/ui/menuStyles';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { CheckIcon, GitHubMark, PlusIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { MultiRepoProjectMark } from '../projects/ProjectIcons';
import { useComposerPlacement } from './composerFrame';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { moveFocusAmong } from '@/components/ui/listKeys';

// Which repository a new task works on: chosen, never assumed, since a task edits real code and
// opens a real pull request. The first row is not a repository: a temporary workspace starts empty
// and publishes nothing, so it is always on offer.

/** Wide enough for `owner/name` on a row and the footer's actions on one line. */
const PANEL_PLACEMENT = { width: 560, maxHeight: 448 } as const;

/** `owner/` and `name`, so the owner can be drawn quieter than the name. */
function splitRepository(repo: string): [string, string] {
  const slash = repo.indexOf('/');
  return slash < 0 ? ['', repo] : [repo.slice(0, slash + 1), repo.slice(slash + 1)];
}

const PROJECT_INK = 'group-data-[chosen=true]:text-muted';

function TemporaryMark({ className }: { className: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.3}
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M8 1.75 13.5 4.9v6.2L8 14.25 2.5 11.1V4.9L8 1.75Z" />
      <path d="M2.5 4.9 8 8l5.5-3.1M8 8v6.25" />
    </svg>
  );
}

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

function resolvePickerTrigger(
  value: string,
  namedProjects: readonly NamedProjectApi[],
  t: ReturnType<typeof useT>,
) {
  if (value === TEMPORARY_WORKSPACE) {
    const shown = t('temporaryWorkspace.name');
    return {
      temporary: true,
      named: false,
      shown,
      triggerLabel: shown,
      triggerTitle: t('temporaryWorkspace.optionHint'),
    };
  }
  if (isNamedProject(value)) {
    const selectedProject = namedProjects.find((project) => project.id === namedProjectId(value));
    const shown = selectedProject?.name ?? t('projects.unnamed');
    const summary = selectedProject?.repositories.map((item) => item.repo).join(', ');
    return {
      temporary: false,
      named: true,
      shown,
      triggerLabel: shown,
      triggerTitle: selectedProject && summary ? `${selectedProject.name} (${summary})` : shown,
    };
  }
  const [, name] = splitRepository(value);
  return {
    temporary: false,
    named: false,
    shown: value,
    triggerLabel: value ? name : t('composer.repositoryPlaceholder'),
    triggerTitle: value || t('composer.repositoryPlaceholder'),
  };
}

function PickerTriggerIcon({ temporary, named }: { temporary: boolean; named: boolean }) {
  if (temporary) return <TemporaryMark className={`h-4 w-4 shrink-0 ${PROJECT_INK}`} />;
  if (named) return <MultiRepoProjectMark className={`h-4 w-4 shrink-0 ${PROJECT_INK}`} />;
  return <GitHubMark className={PROJECT_INK} />;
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
  const t = useT();
  if (projects.length === 0) return null;
  return (
    <>
      <div className={`${MENU_HEADING} px-2.5 pt-1.5 pb-0.5`}>{t('projects.groupHeading')}</div>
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
      {showRepoHeading ? (
        <div className={`${MENU_HEADING} px-2.5 pt-2 pb-0.5`}>
          {t('projects.repositoriesHeading')}
        </div>
      ) : null}
    </>
  );
}

export function RepositoryPicker({
  repos,
  namedProjects = [],
  value,
  onChange,
  open,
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
}: {
  repos: string[];
  namedProjects?: NamedProjectApi[];
  value: string;
  onChange: (repo: string) => void;
  open: boolean;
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
}) {
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  // Placed before the search field takes focus below: a hidden panel cannot.
  const menuStyle = useAnchoredPopover(open, trigger, panel, useComposerPlacement(PANEL_PLACEMENT));
  useDismissOutside(open, [panel, trigger], () => onOpenChange(false));
  useTopLayerEscape(open, () => close(), trigger);

  // Case-insensitive, so `alice/…` does not sort after every `Zeta-Org/…`.
  const sorted = useMemo(
    () =>
      [...new Set(repos)].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })),
    [repos],
  );
  const temporaryLabel = t('temporaryWorkspace.option');
  const { needle, matches, projectMatches, showTemporary, first, nothingToChoose } =
    resolvePickerSearch(sorted, namedProjects, disconnected, query, t('temporaryWorkspace.name'));

  // The open menu must own the caret, also when a restored draft opens it during a config update.
  useLayoutEffect(() => {
    if (open) search.current?.focus();
  }, [open]);

  // A search ends with the panel it was typed in.
  useEffect(() => {
    if (!open) setQuery('');
  }, [open]);

  function close() {
    onOpenChange(false);
    trigger.current?.focus();
  }

  function choose(repo: string) {
    onChange(repo);
    onOpenChange(false);
    (returnFocusTo?.current ?? trigger.current)?.focus();
  }

  const { temporary, named, shown, triggerLabel, triggerTitle } = resolvePickerTrigger(
    value,
    namedProjects,
    t,
  );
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
    <>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={`${t('composer.repository')}: ${shown || t('composer.repositoryPlaceholder')}`}
        title={triggerTitle}
        onClick={() => onOpenChange(!open)}
        data-chosen={Boolean(value)}
        className={`ui-focus-ring group inline-flex min-w-0 max-w-full items-center font-medium ui-press-wide hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        } ${value ? 'text-foreground' : 'text-accent'}`}
      >
        <PickerTriggerIcon temporary={temporary} named={named} />
        {/* The name alone: the owner repeats across most rows and would take the room the name
            needs. */}
        <span className="min-w-0 max-w-[16rem] truncate">{triggerLabel}</span>
        <PopupChevron open={open} />
      </button>
      {open ? (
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
            {nothingToChoose ? (
              <p className={`${MENU_EMPTY_START} !py-3 leading-relaxed`}>
                {needle
                  ? t('composer.repositoryNoMatch', { query: query.trim() })
                  : t('composer.repositoryMissing')}
              </p>
            ) : null}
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
      ) : null}
    </>
  );
}
