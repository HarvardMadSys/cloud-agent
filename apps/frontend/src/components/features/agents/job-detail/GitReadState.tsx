'use client';

import { useT } from '@/components/providers';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { ownerFailureMessage } from '../adapt/jobState';
import { ErrorText } from '@/components/ui/ErrorText';

/**
 * Why the Git panel could not read the workspace: the read was larger than
 * the host returns (`'too-large'`), or another failure, in words.
 */
export type GitReadFailure = 'too-large' | Message;

/** The Git panel's read of the workspace, as far as it has got. */
export interface GitRead {
  live: AgentGitWorkspaceApi | null;
  loading: boolean;
  failure: GitReadFailure | null;
}

/** What a failed read of the workspace's Git means for the panel. */
export function gitReadFailure(cause: unknown): GitReadFailure {
  // The host stops a workspace command whose output passes its bound (2 MiB
  // unless an administrator changed it) and answers 413: the diff of
  // thousands of files, or of one very large file. Its own words are a
  // lowercase log line, so the panel says what happened in its own.
  if (cause instanceof APIError && cause.statusCode === 413) return 'too-large';
  return failure(cause, 'gitPanel.loadFailed');
}

function chipKey({ live, loading, failure }: GitRead): TranslationKey | null {
  // A read too large to show is explained under the tabs, with what to do.
  if (failure === 'too-large') return null;
  // Another failure's own words are under the tabs.
  if (failure) return 'gitPanel.unavailable';
  // Silent while the workspace is still answering: a badge that appears only
  // to vanish reads as a fault. The Refresh button carries the wait.
  return !loading && !live?.available ? 'gitPanel.notReady' : null;
}

/** The chip beside the panel's heading when the workspace's Git cannot be read. */
export function GitReadChip({ read }: { read: GitRead }) {
  const t = useT();
  const key = chipKey(read);
  return key ? (
    <span className="rounded bg-gray-100 dark:bg-white/5 px-2 py-1 text-[12px] text-gray-500 dark:text-gray-400">
      {t(key)}
    </span>
  ) : null;
}

/**
 * What a failed read says, under the panel's tabs. A read too large to show
 * says so and where the files can be seen instead: the download, for a
 * temporary workspace, and the Files tab, whose Changes list names them all.
 */
export function GitReadNotice({
  failure,
  scratch,
  onShowFiles,
}: {
  failure: GitReadFailure | null;
  scratch: boolean;
  onShowFiles?: () => void;
}) {
  const t = useT();
  if (!failure) return null;
  if (failure !== 'too-large') {
    return <ErrorText className="text-xs">{ownerFailureMessage(say(t, failure))}</ErrorText>;
  }
  return (
    <div className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-5 py-10 text-center">
      <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
        {t('gitPanel.tooLarge')}
      </p>
      <p className="mt-1 text-xs leading-5 text-muted">
        {t(scratch ? 'gitPanel.tooLargeNextScratch' : 'gitPanel.tooLargeNext')}
      </p>
      {onShowFiles ? (
        <button
          type="button"
          onClick={onShowFiles}
          className="ui-focus-ring mt-4 rounded-md border border-gray-200 dark:border-white/10 px-2.5 py-1 text-xs text-gray-500 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-white/5"
        >
          {t('gitPanel.openFiles')}
        </button>
      ) : null}
    </div>
  );
}

function noChangesKey({ live, loading, failure }: GitRead): TranslationKey | null {
  // What could not be read is said under the tabs: it may have changes.
  if (failure) return null;
  // Only a read of the workspace that found nothing says there is nothing.
  if (live?.available) return 'gitPanel.noChanges';
  if (loading || !live) return 'conversationPage.loadingChanges';
  return 'gitPanel.notReadyChanges';
}

/** The changed-files view when it has no file to draw: why, or that there are none. */
export function NoChanges({ read }: { read: GitRead }) {
  const t = useT();
  const key = noChangesKey(read);
  return key ? (
    <div
      role={key === 'conversationPage.loadingChanges' ? 'status' : undefined}
      className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-5 py-12 text-center text-sm text-muted"
    >
      {t(key)}
    </div>
  ) : null;
}
