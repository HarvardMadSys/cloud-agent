'use client';

import Link from 'next/link';
import { useT } from '@/components/providers';
import { GitHubMark } from './GitHubMark';

// A notice above the composer for what GitHub still needs before a repository can be chosen: giving
// the App a repository or, when `unavailable`, waiting for the deployment's App to load again,
// which needs nothing from the user.
export function ConnectSourceControl({
  unavailable = false,
  onAction,
  pending = false,
}: {
  unavailable?: boolean;
  onAction?: () => void;
  pending?: boolean;
}) {
  const t = useT();
  const title = unavailable
    ? t('connect.titleTemporarilyUnavailable')
    : t('connect.titleRepositories');
  const body = unavailable
    ? t('connect.bodyTemporarilyUnavailable')
    : t('connect.bodyRepositories');
  const actionLabel = pending ? t('connect.leaving') : t('connect.actionRepositories');
  const actionClass =
    'ui-press inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-gray-900 dark:bg-gray-100 px-3.5 py-2 text-[13px] font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white disabled:cursor-wait disabled:opacity-70';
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
        <GitHubMark className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-50">{title}</h2>
        <p className="mt-0.5 text-[13px] leading-relaxed text-secondary">{body}</p>
      </div>
      {unavailable ? null : onAction ? (
        <button type="button" onClick={onAction} disabled={pending} className={actionClass}>
          {actionLabel}
          {arrow}
        </button>
      ) : (
        <Link href="/settings/integrations" className={actionClass}>
          {actionLabel}
          {arrow}
        </Link>
      )}
    </div>
  );
}
