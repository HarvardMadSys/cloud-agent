'use client';

import Link from 'next/link';
import { useT } from '@/components/providers';
import { GitHubMark } from '@/components/ui/icons';
import '@/lib/i18n/dictionaries/sourceControlNotice';

const COPY = {
  repositories: {
    title: 'connect.titleRepositories',
    body: 'connect.bodyRepositories',
    action: 'connect.actionRepositories',
    pending: 'connect.leaving',
  },
  service: {
    title: 'connect.titleTemporarilyUnavailable',
    body: 'connect.bodyTemporarilyUnavailable',
  },
  reading: {
    title: 'connect.titleReading',
    body: 'connect.bodyReading',
  },
  withheld: {
    title: 'connect.titleWithheld',
    body: 'connect.bodyWithheld',
    action: 'connect.actionWithheld',
    pending: 'connect.leaving',
  },
  github: {
    title: 'connect.titleUnreachable',
    body: 'connect.bodyUnreachable',
    action: 'common.retry',
    pending: 'composer.repositoryRefreshing',
  },
} as const;

// A notice above the composer for what a repository still `needs` before it can be chosen: the
// App's access to it, what GitHub withholds, which the integrations explain, the deployment's App
// to load again or GitHub to finish its list, which need nothing from the user, or GitHub to
// answer, which the user may ask for again.
export function ConnectSourceControl({
  needs,
  onAction,
  pending = false,
}: {
  needs: keyof typeof COPY;
  onAction?: () => void;
  pending?: boolean;
}) {
  const t = useT();
  const copy = COPY[needs];
  const actionClass = 'ui-button ui-button-primary shrink-0 text-[13px]';
  const arrow = (
    <svg
      className="h-3.5 w-3.5"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      aria-hidden="true"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M7 17 17 7m0 0H8m9 0v9" />
    </svg>
  );
  return (
    <div
      role="status"
      className="flex flex-col gap-3 rounded-xl border border-gray-200 bg-gray-50 px-4 py-3.5 sm:flex-row sm:items-center dark:border-white/10 dark:bg-gray-950"
    >
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-gray-200 dark:ring-white/10">
        <GitHubMark />
      </span>
      <div className="min-w-0 flex-1">
        <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-50">{t(copy.title)}</h2>
        <p className="mt-0.5 text-[13px] leading-relaxed text-secondary">{t(copy.body)}</p>
      </div>
      {!('action' in copy) ? null : onAction ? (
        <button
          type="button"
          onClick={() => {
            if (!pending) onAction();
          }}
          aria-disabled={pending}
          className={`${actionClass} ui-button-held`}
        >
          {t(pending ? copy.pending : copy.action)}
          {needs === 'repositories' ? arrow : null}
        </button>
      ) : (
        <Link href="/settings/integrations" className={actionClass}>
          {t(copy.action)}
          {arrow}
        </Link>
      )}
    </div>
  );
}
