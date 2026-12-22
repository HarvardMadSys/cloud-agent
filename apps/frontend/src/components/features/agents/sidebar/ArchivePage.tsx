'use client';

import { forwardRef, type ForwardedRef, type ReactNode } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { AGENT_SESSION_SEARCH_MAX_CHARS } from '@/lib/api/agents';
import { FLIP_KEY } from '@/lib/useFlipRows';
import type { ConversationState } from '../types';
import { ArchiveIcon } from './ArchiveControls';
import { projectTitle } from './conversations';
import { CONVERSATION_STATE_KEYS } from './conversationState';

// What Archived shows whatever is archived: its heading and its filters. The page and its outline
// (`ArchiveOutline.tsx`) both draw them.

const FILTER_SELECT = 'ui-input flex min-w-0 text-xs';

function ArchivePageImpl(
  { action, children }: { action?: ReactNode; children: ReactNode },
  ref: ForwardedRef<HTMLElement>,
) {
  const t = useT();
  useDocumentTitle({ key: 'archive.title' });
  return (
    <section
      ref={ref}
      className="relative mx-auto w-full max-w-5xl px-4 py-8 sm:px-5 sm:py-12 lg:px-6 lg:py-16"
      aria-labelledby="archive-page-title"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1
            id="archive-page-title"
            className="text-[1.75rem] font-semibold leading-tight tracking-[-0.024em] text-foreground"
          >
            {t('archive.title')}
          </h1>
          <p className="mt-2 max-w-xl text-pretty text-[15px] leading-[1.375rem] text-secondary">
            {t('archive.subtitle')}
          </p>
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export const ArchivePage = forwardRef(ArchivePageImpl);

export function ArchiveFilters({
  search,
  state,
  repo,
  repos,
  disabled,
  onSearch,
  onState,
  onRepo,
}: {
  search: string;
  state: ConversationState | '';
  repo: string;
  /** The projects with archived tasks. The chosen one stays listed when it is not among them. */
  repos: string[];
  disabled: boolean;
  onSearch: (search: string) => void;
  onState: (state: ConversationState | '') => void;
  onRepo: (repo: string) => void;
}) {
  const t = useT();
  return (
    <div
      {...{ [FLIP_KEY]: 'filters' }}
      className="my-7 grid grid-cols-2 gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(130px,auto)_minmax(140px,auto)]"
    >
      <label className="col-span-2 flex min-h-8 min-w-0 items-center gap-2 rounded-lg border border-border bg-surface px-3 text-secondary focus-within:border-focus focus-within:ring-1 focus-within:ring-focus sm:col-span-1 [@media(pointer:coarse)]:min-h-11">
        <ArchiveIcon name="search" className="h-4 w-4 shrink-0" />
        <span className="sr-only">{t('archive.search')}</span>
        <input
          type="search"
          value={search}
          // The API refuses a longer search.
          maxLength={AGENT_SESSION_SEARCH_MAX_CHARS}
          disabled={disabled}
          onChange={(event) => onSearch(event.target.value)}
          placeholder={t('archive.search')}
          className="min-w-0 flex-1 bg-transparent py-1 text-xs text-foreground outline-none placeholder:text-muted disabled:opacity-50"
        />
      </label>
      <Select
        aria-label={t('archive.statusFilter')}
        icon={<ArchiveIcon name="filter" className="h-4 w-4" />}
        value={state}
        disabled={disabled}
        onValueChange={onState}
        className={FILTER_SELECT}
        options={[
          { value: '', label: t('archive.allStates') },
          ...Object.entries(CONVERSATION_STATE_KEYS).map(([value, key]) => ({
            value: value as ConversationState,
            label: t(key),
          })),
        ]}
      />
      <Select
        aria-label={t('archive.projectFilter')}
        icon={<ArchiveIcon name="folder" className="h-4 w-4" />}
        value={repo}
        disabled={disabled}
        onValueChange={onRepo}
        className={FILTER_SELECT}
        options={[
          { value: '', label: t('archive.allProjects') },
          ...(repo && !repos.includes(repo) ? [{ value: repo, label: projectTitle(repo, t) }] : []),
          ...repos.map((value) => ({ value, label: projectTitle(value, t) })),
        ]}
      />
    </div>
  );
}
