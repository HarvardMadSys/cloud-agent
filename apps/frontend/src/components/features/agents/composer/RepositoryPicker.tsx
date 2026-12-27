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
import type { TranslationKey } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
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
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { CheckIcon, GitHubMark, PlusIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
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

export function RepositoryPicker({
  repos,
  note = null,
  value,
  onChange,
  open,
  onOpenChange,
  onRefresh,
  refreshing,
  onConfigure,
  onCreate,
  createDisabled,
  returnFocusTo,
  disconnected,
  onConnect,
}: {
  repos: string[];
  /** Why some of the account's repositories may be missing here. */
  note?: TranslationKey | null;
  value: string;
  onChange: (repo: string) => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRefresh: () => void;
  refreshing: boolean;
  /** Go straight to GitHub to add repositories; without it, the Integrations page. */
  onConfigure?: () => void;
  onCreate: () => void;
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
  const needle = query.trim().toLocaleLowerCase();
  const matches = needle
    ? sorted.filter((repo) => repo.toLocaleLowerCase().includes(needle))
    : sorted;
  const temporaryLabel = t('temporaryWorkspace.option');
  // Found by its name only: "(no repository)" would answer a search for a repository. Under a
  // search the repositories come first, and Enter takes the first row shown either way.
  const showTemporary =
    !needle || t('temporaryWorkspace.name').toLocaleLowerCase().includes(needle);
  const first = needle
    ? (matches[0] ?? (showTemporary ? TEMPORARY_WORKSPACE : undefined))
    : TEMPORARY_WORKSPACE;
  // Nothing matches the search; or, connected, no repository has been given to the App yet.
  const nothingToChoose = needle
    ? matches.length === 0 && !showTemporary
    : sorted.length === 0 && !disconnected;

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

  const temporary = value === TEMPORARY_WORKSPACE;
  const rowClass = (chosen: boolean) => (chosen ? MENU_ROW_SELECTED : MENU_ROW);
  const shown = temporary ? t('temporaryWorkspace.name') : value;
  const [, name] = splitRepository(value);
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
  const configure = (
    <>
      <PlusIcon />
      <span className="truncate">{t('composer.repositoryConfigure')}</span>
    </>
  );

  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={`${t('composer.repository')}: ${shown || t('composer.repositoryPlaceholder')}`}
        title={
          temporary
            ? t('temporaryWorkspace.optionHint')
            : value || t('composer.repositoryPlaceholder')
        }
        onClick={() => onOpenChange(!open)}
        data-chosen={Boolean(value)}
        className={`ui-focus-ring group inline-flex min-w-0 max-w-full items-center font-medium ui-press-wide hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        } ${value ? 'text-foreground' : 'text-accent'}`}
      >
        {temporary ? (
          <TemporaryMark className={`h-4 w-4 shrink-0 ${PROJECT_INK}`} />
        ) : (
          <GitHubMark className={PROJECT_INK} />
        )}
        {/* The name alone: the owner repeats across most rows and would take the room the name
            needs. */}
        <span className="min-w-0 max-w-[16rem] truncate">
          {temporary ? shown : value ? name : t('composer.repositoryPlaceholder')}
        </span>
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
          {disconnected && onConnect ? (
            <div className={MENU_FOOTER}>
              <button
                type="button"
                onClick={() => {
                  onOpenChange(false);
                  onConnect();
                }}
                className={MENU_FOOTER_ACTION}
              >
                <GitHubMark />
                <span className="truncate">{t('temporaryWorkspace.connect')}</span>
              </button>
            </div>
          ) : null}
          {disconnected ? null : (
            // No padding above or below: on a phone the list needs the room.
            <div className="shrink-0 border-t border-border px-1.5">
              <button
                type="button"
                disabled={createDisabled}
                onClick={() => {
                  close();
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
          )}
          {disconnected ? null : (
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
                    onOpenChange(false);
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
          )}
        </div>
      ) : null}
    </>
  );
}
