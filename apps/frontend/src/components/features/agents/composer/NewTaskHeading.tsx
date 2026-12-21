'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import type { WorkInsights } from '@/lib/api/insights';
import { UserAvatar } from './UserAvatar';

/**
 * The room the suggestions take under the box: a row of chips, and under it
 * the two lines a chip's advice can run to.
 */
export const SUGGESTIONS_ROOM = 'mt-5 min-h-[78px]';

/**
 * New task's column in the main pane. In a pane taller than what it holds, the
 * column sits a little above the middle: the pane's lower padding is the
 * larger. The pane is a minimum height, not a fixed one, so a taller column
 * (a first visit's steps, a notice, a long draft) starts at the top and the
 * page scrolls. A short window keeps less above the heading, so the box
 * starts in its top two fifths.
 */
export function NewTaskFrame({ busy, children }: { busy?: boolean; children: ReactNode }) {
  return (
    <div className="flex min-h-full flex-col justify-center px-4 pb-8 pt-4 sm:px-6 sm:pb-[14vh] sm:pt-6 [@media(min-height:800px)]:sm:pt-12">
      <section aria-busy={busy || undefined} className="mx-auto w-full max-w-[45rem]">
        {children}
      </section>
    </div>
  );
}

/**
 * What New task shows while its config loads: the outlines of the avatar, the
 * heading and the box, each the size of what replaces it, so nothing moves
 * when the config arrives. `suggestions` keeps the room the chips take.
 */
export function NewTaskSkeleton({ suggestions = false }: { suggestions?: boolean }) {
  const t = useT();
  return (
    <NewTaskFrame busy>
      <div className="flex flex-col items-center">
        <div
          aria-hidden="true"
          className="h-12 w-12 rounded-[14px] bg-surface-hover motion-safe:animate-pulse"
        />
        <div
          aria-hidden="true"
          className="mt-5 h-8 w-72 max-w-full rounded-lg bg-surface-hover motion-safe:animate-pulse sm:h-[39px]"
        />
        <p aria-live="polite" className="mt-2.5 text-[15px] leading-[22px] text-muted">
          {t('common.loading')}
        </p>
      </div>
      <div
        aria-hidden="true"
        className="mt-8 h-[150px] rounded-2xl border border-border bg-surface-muted motion-safe:animate-pulse"
      />
      {suggestions ? <div aria-hidden="true" className={SUGGESTIONS_ROOM} /> : null}
    </NewTaskFrame>
  );
}

/** The avatar over the heading, and the line under it. */
export function NewTaskHeading({
  view,
  temporary,
  firstVisit,
}: {
  view?: WorkInsights | null;
  temporary: boolean;
  firstVisit: boolean;
}) {
  const t = useT();
  return (
    <div className="ui-welcome-enter flex flex-col items-center text-center">
      <UserAvatar view={view} />
      <h1 className="mt-5 text-balance text-[1.75rem] font-semibold leading-8 tracking-[-0.026em] text-foreground sm:text-[2.125rem] sm:leading-[39px]">
        {t('composer.heading')}
      </h1>
      <p className="mt-2.5 max-w-md text-balance text-[15px] leading-[22px] text-muted">
        {temporary && firstVisit
          ? t('composer.subheadingTemporary')
          : firstVisit
            ? t('composer.subheadingFirstVisit')
            : t('composer.subheading')}
      </p>
    </div>
  );
}
