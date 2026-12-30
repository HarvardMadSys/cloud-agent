'use client';

import { forwardRef, type ForwardedRef, type ReactNode } from 'react';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { FolderIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { AGENT_SESSION_SEARCH_MAX_CHARS } from '@/lib/api/agents';
import { FLIP_KEY } from '@/lib/useFlipRows';
import { PageHeader } from '@/components/ui/PageHeader';
import { BarTitle, PhoneBar } from '@/components/ui/phoneBar';
import { usePhone } from '@/lib/phoneScreen';
import type { ConversationState } from '../types';
import { ArchiveIcon } from './ArchiveControls';
import { projectTitle } from './conversations';
import { CONVERSATION_STATE_KEYS } from './conversationState';

// What Archived shows whatever is archived: its heading and its filters. The page and its outline
// (`ArchiveOutline.tsx`) both draw them.

const FILTER_SELECT = 'ui-input flex min-w-0';

function ArchivePageImpl(
  { action, children }: { action?: ReactNode; children: ReactNode },
  ref: ForwardedRef<HTMLElement>,
) {
  const t = useT();
  useDocumentTitle({ key: 'archive.title' });
  const phone = usePhone();
  return (
    <section
      ref={ref}
      className="relative mx-auto w-full max-w-5xl px-4 py-8 sm:px-5 sm:py-12 lg:px-6 lg:py-16 phone:px-4 phone:pb-10 phone:pt-4"
      aria-labelledby="archive-page-title"
    >
      {phone ? (
        <>
          <PhoneBar>
            <BarTitle title={t('archive.title')} titleId="archive-page-title" />
          </PhoneBar>
          {action ? <div className="flex">{action}</div> : null}
        </>
      ) : (
        <PageHeader title={t('archive.title')} titleId="archive-page-title" actions={action} />
      )}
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
      className="my-7 phone:my-4 grid grid-cols-2 gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(130px,auto)_minmax(140px,auto)]"
    >
      <SearchField
        value={search}
        // The API refuses a longer search.
        maxLength={AGENT_SESSION_SEARCH_MAX_CHARS}
        disabled={disabled}
        onChange={onSearch}
        label={t('archive.search')}
        className="col-span-2 sm:col-span-1"
      />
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
        icon={<FolderIcon />}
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
