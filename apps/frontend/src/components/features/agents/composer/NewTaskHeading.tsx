'use client';

import { useT } from '@/components/providers';
import type { WorkInsights } from '@/lib/api/insights';
import { UserAvatar } from './UserAvatar';

/** What New task shows while its config loads: the avatar's and the box's outlines. */
export function NewTaskSkeleton() {
  const t = useT();
  return (
    <section aria-busy="true" className="mx-auto w-full max-w-3xl px-4 pb-8 pt-4 sm:px-6 md:pt-8">
      <div
        aria-hidden="true"
        className="mx-auto h-14 w-14 rounded-2xl bg-surface-hover motion-safe:animate-pulse"
      />
      <p aria-live="polite" className="mt-2 text-center text-sm text-muted">
        {t('common.loading')}
      </p>
      <div
        aria-hidden="true"
        className="mt-5 h-60 rounded-xl border border-border bg-surface-muted motion-safe:animate-pulse"
      />
    </section>
  );
}

/** The avatar beside the heading, and the line under it. */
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
    <div className="ui-welcome-enter">
      <div className="flex items-center justify-center gap-3">
        <UserAvatar view={view} />
        <h1 className="min-w-0 text-balance text-2xl font-semibold leading-tight tracking-[-0.02em] text-foreground sm:text-[1.75rem]">
          {t('composer.heading')}
        </h1>
      </div>
      <p className="mx-auto mt-2 max-w-md text-balance text-center text-sm leading-5 text-muted">
        {temporary && firstVisit
          ? t('composer.subheadingTemporary')
          : firstVisit
            ? t('composer.subheadingFirstVisit')
            : t('composer.subheading')}
      </p>
    </div>
  );
}
