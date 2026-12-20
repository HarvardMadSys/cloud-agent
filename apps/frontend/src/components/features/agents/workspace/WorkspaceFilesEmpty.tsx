'use client';

import { useCallback, useEffect, useRef } from 'react';

import { useT } from '@/components/providers';

import type { WorkspaceDirectory } from './useWorkspaceFiles';

/**
 * Whether the Files pane has nothing to list or show: the workspace's top
 * folder, read in full, holds nothing, no file is open, and no change names a
 * file (a file the run deleted is still listed under Changes). A conversation
 * without a repository starts this way.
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
 * The empty state's Refresh files, which keeps keyboard focus in the pane. When
 * the reload finds files, the list replaces the empty state and the focused
 * button with it, so focus moves to `target`. It moves only if it fell to the
 * page with the button, not if the reader has gone on elsewhere.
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

/** The Files pane of an empty workspace, laid out like the Terminal tab's empty state. */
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
      <p className="mt-1 max-w-sm text-xs leading-5 text-gray-500 dark:text-gray-400">
        {t('workspaceFiles.emptyNote')}
      </p>
      {/* Not `disabled` while it reads: Chromium would move focus off the button. */}
      <button
        type="button"
        onClick={refreshing ? undefined : onRefresh}
        aria-disabled={refreshing}
        className="mt-4 inline-flex items-center rounded-md border border-gray-200 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 aria-disabled:opacity-50 dark:border-white/10 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-white/5"
      >
        {t('workspaceFiles.refresh')}
      </button>
    </div>
  );
}
