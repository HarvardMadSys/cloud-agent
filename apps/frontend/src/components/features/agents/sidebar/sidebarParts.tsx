'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { PencilIcon } from '@/components/ui/icons';
import { SectionLink } from '../SectionLink';
import { returnToPage } from '../sectionOpening';
import { ActiveRowBar } from './ActiveRowBar';
import { SIDEBAR_SECTION_LABEL } from './SidebarBrand';

// The task list's fixed parts, which the list itself and the frame the server draws for it
// (`OpeningShell`) share, so that neither moves when one takes the other's place.

export function NewTaskLink({ current }: { current: boolean }) {
  const t = useT();
  return (
    <Link
      href="/"
      // In full, page and all, so the click does not wait for the server.
      prefetch
      onNavigate={() => returnToPage('/')}
      aria-current={current ? 'page' : undefined}
      className="ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md bg-surface-raised px-2 text-[13.5px] font-medium leading-5 text-foreground shadow-xs ring-1 ring-inset ring-border transition-[background-color,box-shadow] hover:ring-border-control active:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
    >
      <PencilIcon className="text-accent" />
      {t('sidebar.newTask')}
    </Link>
  );
}

/** The row over the projects, with the list's own buttons at its end. */
export function ProjectsHeading({ children }: { children: ReactNode }) {
  const t = useT();
  return (
    <div
      // Or the rows that slide under it (`useFlipRows`) would pass over it.
      data-flip-key="projects"
      className="mt-5 flex min-h-8 flex-wrap items-center justify-between gap-x-2 pl-2"
    >
      <span className={SIDEBAR_SECTION_LABEL}>{t('sidebar.projects')}</span>
      <div className="ml-auto flex items-center">{children}</div>
    </div>
  );
}

export function ArchivedTasksLink({ current }: { current: boolean }) {
  const t = useT();
  return (
    <SectionLink
      href="/archived"
      aria-current={current ? 'page' : undefined}
      className={`ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 text-[13.5px] leading-5 transition-colors [@media(pointer:coarse)]:min-h-11 ${
        current
          ? 'relative bg-surface-hover font-medium text-foreground active:bg-border'
          : 'text-secondary hover:bg-surface-hover hover:text-foreground active:bg-border'
      }`}
    >
      {current ? <ActiveRowBar /> : null}
      <svg
        className="h-4 w-4 shrink-0"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <rect x="2" y="3" width="12" height="3" rx="1" />
        <path d="M3 6v5.5A1.5 1.5 0 0 0 4.5 13h7a1.5 1.5 0 0 0 1.5-1.5V6M6.5 9h3" />
      </svg>
      {t('sidebar.archived')}
    </SectionLink>
  );
}
