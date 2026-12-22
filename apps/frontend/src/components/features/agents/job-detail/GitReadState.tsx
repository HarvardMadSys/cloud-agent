'use client';

import { useT } from '@/components/providers';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { ownerFailureMessage } from '../adapt/jobState';
import { isTooLarge } from '../readFailures';
import type { AgentJob } from '../types';
import { ErrorText } from '@/components/ui/ErrorText';

/** `'too-large'`: the read was larger than the host returns. */
export type GitReadFailure = 'too-large' | Message;

interface GitRead {
  live: AgentGitWorkspaceApi | null;
  loading: boolean;
  failure: GitReadFailure | null;
}

export function gitReadFailure(cause: unknown): GitReadFailure {
  return isTooLarge(cause) ? 'too-large' : failure(cause, 'gitPanel.loadFailed');
}

/** The failure that the status read says a full read would end in, without making one. */
export function knownFailure(job: Pick<AgentJob, 'workspaceGitTooLarge'>): GitReadFailure | null {
  return job.workspaceGitTooLarge ? 'too-large' : null;
}

function chipKey({ live, loading, failure }: GitRead): TranslationKey | null {
  if (failure === 'too-large') return null;
  if (failure) return 'gitPanel.unavailable';
  // Silent while the workspace is still answering: a badge that appears only to vanish reads as a
  // fault.
  return !loading && !live?.available ? 'gitPanel.notReady' : null;
}

export function GitReadChip({ read }: { read: GitRead }) {
  const t = useT();
  const key = chipKey(read);
  return key ? (
    <span className="rounded bg-gray-100 dark:bg-white/5 px-2 py-1 text-[12px] text-secondary">
      {t(key)}
    </span>
  ) : null;
}

/**
 * What a failed read says, under the panel's tabs. A read too large to show says where the files
 * can be seen instead.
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
    <div className="px-5 py-10 text-center">
      <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
        {t('gitPanel.tooLarge')}
      </p>
      <p className="mt-1 text-xs leading-5 text-secondary">
        {t(scratch ? 'gitPanel.tooLargeNextScratch' : 'gitPanel.tooLargeNext')}
      </p>
      {onShowFiles ? (
        <button
          type="button"
          onClick={onShowFiles}
          className="ui-focus-ring mt-4 rounded-md border border-gray-200 dark:border-white/10 px-2.5 py-1 text-xs text-secondary hover:bg-gray-50 dark:hover:bg-white/5"
        >
          {t('gitPanel.openFiles')}
        </button>
      ) : null}
    </div>
  );
}

function noChangesKey({ live, loading, failure }: GitRead): TranslationKey | null {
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
      className="px-5 py-12 text-center text-sm text-secondary"
    >
      {t(key)}
    </div>
  ) : null;
}
