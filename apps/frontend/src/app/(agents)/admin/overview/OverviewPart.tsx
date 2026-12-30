'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';

import { DETAIL_LINK, FINE_PRINT } from '../console';
import type { PartRead } from '../useAdminRead';
import { USAGE_DAYS } from './present';

/** One row of a list in a part: a name, and what is said of it at the far end. */
export const LIST_ROW =
  'flex min-h-[2.5625rem] items-center justify-between gap-6 border-b border-border/60 py-2.5 text-sm leading-5';

/**
 * One of the lower parts: its heading with a link to the page it is from, and its rows. Why a read
 * failed is said once for the page, so the part only says that it has nothing to show.
 */
export function OverviewPart<T>({
  title,
  href,
  page,
  scope,
  about,
  read,
  loading,
  children,
}: {
  title: string;
  href?: string;
  /** The name of the page behind `href`. */
  page?: string;
  /** What the figures count, where the part has no link. */
  scope?: string;
  about?: ReactNode;
  read: PartRead<T>;
  /** What stands in the rows' place, as tall as they will be. */
  loading: ReactNode;
  children: (data: T) => ReactNode;
}) {
  return (
    <Section
      title={title}
      about={about}
      actions={
        href ? (
          <Link
            href={href}
            prefetch={false}
            aria-label={`${page}: ${title}`}
            className={`text-sm ${DETAIL_LINK}`}
          >
            {page}
          </Link>
        ) : (
          <span className={FINE_PRINT}>{scope}</span>
        )
      }
    >
      <div className="-mt-2">
        {read.data !== null ? (
          children(read.data)
        ) : read.error === null ? (
          loading
        ) : (
          <p className="py-2.5 text-sm leading-5 text-secondary">Could not load.</p>
        )}
      </div>
    </Section>
  );
}

const ONE_LINE = 'py-2.5 text-sm leading-5';

/** What a part about the week's turns has where there were none. */
export function NoTurns() {
  return <EmptyState className={ONE_LINE}>No turns in the last {USAGE_DAYS} days</EmptyState>;
}

/** Its outline, as tall. */
export function NoTurnsOutline() {
  return (
    <div className={ONE_LINE}>
      <span className="flex h-5 items-center">
        <Bone className="h-2.5 w-40" />
      </span>
    </div>
  );
}
