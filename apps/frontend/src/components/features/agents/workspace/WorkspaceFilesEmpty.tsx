'use client';

import { useCallback, useEffect, useRef } from 'react';

import { useT } from '@/components/providers';

import type { WorkspaceDirectory } from './useWorkspaceFiles';

/**
 * Nothing to list or show, as in a new conversation without a repository. A file the run deleted
 * is still listed under Changes, so it counts.
 */
export function workspaceIsEmpty(
  root: WorkspaceDirectory | undefined,
  view: { directoryPath: string | null; selected: string | null; changes: number },
): boolean {
  return (
    root?.entries?.length === 0 &&
    !root.truncated &&
    view.directoryPath === null &&
    view.selected === null &&
    view.changes === 0
  );
}

/**
 * The empty state's Refresh, which keeps keyboard focus in the pane: when files replace the
 * button, focus moves to `target`, unless the reader has gone on elsewhere.
 */
export function useRefreshFromEmpty(
  empty: boolean,
  reload: () => void,
  target: () => HTMLElement | null | undefined,
): () => void {
  const pressed = useRef(false);
  const targetRef = useRef(target);
  targetRef.current = target;
  useEffect(() => {
    if (empty || !pressed.current) return;
    pressed.current = false;
    if (document.activeElement === document.body)
      targetRef.current()?.focus({ preventScroll: true });
  }, [empty]);
  return useCallback(() => {
    pressed.current = true;
    reload();
  }, [reload]);
}

export function WorkspaceFilesEmpty({
  refreshing,
  onRefresh,
}: {
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const t = useT();
  return (
    <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 py-10 text-center">
      <span className="mb-3 rounded-lg border border-gray-200 p-2 text-gray-500 dark:border-white/10 dark:text-gray-400">
        <svg aria-hidden="true" className="h-5 w-5" fill="none" viewBox="0 0 24 24">
          <path
            d="M3 7a2 2 0 0 1 2-2h3.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"
            stroke="currentColor"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth="1.6"
          />
        </svg>
      </span>
      <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
        {t('workspaceFiles.emptyTitle')}
      </p>
      <p className="mt-1 max-w-sm text-xs leading-5 text-secondary">
        {t('workspaceFiles.emptyNote')}
      </p>
      {/* Not `disabled` while it reads: Chromium would move focus off the button. */}
      <button
        type="button"
        onClick={refreshing ? undefined : onRefresh}
        aria-disabled={refreshing}
        className="mt-4 inline-flex items-center rounded-md border border-gray-200 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus aria-disabled:opacity-50 dark:border-white/10 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-white/5"
      >
        {t('workspaceFiles.refresh')}
      </button>
    </div>
  );
}
