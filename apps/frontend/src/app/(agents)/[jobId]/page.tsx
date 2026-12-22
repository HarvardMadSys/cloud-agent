'use client';

import Link from 'next/link';
import { useEffect, useRef } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useAuth } from '@/components/providers';
import { useT } from '@/components/providers/LocaleProvider';
import { markConversationRead } from '@/components/features/agents/sidebar/useConversationReadState';
import { usePathname } from 'next/navigation';
import { ThreadHistoryButton } from '@/components/features/agents/conversation/ThreadHistoryButton';
import { JobDetail } from '@/components/features/agents/JobDetail';
import { useFoldSidebarWhenSandboxStarts } from '@/components/features/agents/sidebar/sidebarFold';
import {
  conversationAt,
  showTurn,
  useConversationOnPage,
} from '@/components/features/agents/conversation/turnAddress';
import { TaskOpeningView } from '@/components/features/agents/job-detail/TaskOpeningView';
import { useShownTaskOpening, type TaskOpening } from '@/components/features/agents/taskOpening';
import { isUnknownTaskAddress } from '@/components/features/agents/taskAddress';
import { useAgentJob } from '@/components/features/agents/useAgentJob';
import { useSkeleton } from '@/lib/useSkeleton';

export default function AgentJobPage() {
  // `showTurn` moves the address within this mounted conversation and `showTask` to another task:
  // usePathname follows both, while useParams keeps the original segment.
  const pathname = usePathname();
  const jobId = pathname?.split('/').filter(Boolean).at(-1) ?? '';
  const { state } = useAuth();
  const userId = state.user?.id;
  // Another task starts anew, so nothing of the one being left is ever drawn as its own.
  const key = JSON.stringify([userId, conversationAt(jobId)]);
  return <AgentJobContent key={key} jobId={jobId} userId={userId} />;
}

/** An address no task can have, such as a mistyped `/pricing`: the page is missing, not a task. */
function NoSuchPage() {
  const t = useT();
  useDocumentTitle({ key: 'notFound.title' });
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-4">
      <h1 className="text-xl font-semibold text-foreground">{t('notFound.title')}</h1>
      <p className="max-w-md text-center text-sm text-secondary">{t('notFound.body')}</p>
      <Link href="/" className="text-sm font-medium ui-link">
        {t('notFound.home')}
      </Link>
    </div>
  );
}

/**
 * The outline a task's page draws until its conversation is read, and for a
 * moment over it: `drawn` is null once there is none. A task that opens
 * quickly has only its title drawn, and an outline that was shown stays long
 * enough not to flash, then fades out over the conversation, which is on the
 * page and in reach as soon as it is read. Opening another task, or leaving,
 * ends that at once.
 */
function useTaskOutline(jobId: string, opening: TaskOpening | null, loading: boolean) {
  // The load's name. The page moves from an earlier turn to the newest within
  // one load, so the turn it opened on goes on naming it.
  const task = useRef(jobId);
  if (opening) task.current = opening.jobId;
  const { phase, carried } = useSkeleton(loading, task.current);
  // The opening is forgotten once its task is read; the outline still shows it.
  const last = useRef(opening);
  if (loading) last.current = opening;
  const drawn = loading || phase !== 'gone' ? { opening: last.current, phase, carried } : null;
  return { drawn, leaving: !loading };
}

function AgentJobContent({ jobId, userId }: { jobId: string; userId?: string }) {
  // An address can name an earlier turn; the page opens the newest one, keeping the query
  // (`?view=`).
  const read = useAgentJob(jobId, {
    keepShown: true,
    onNewerTurn: (newest) => showTurn(newest, jobId),
  });
  const { job, loading, error, reload } = read;
  useConversationOnPage(job?.threadId, jobId);
  const firstRead = loading && !job;
  const opening = useShownTaskOpening(jobId, !firstRead, reload);
  useDocumentTitle(opening?.title || job?.title || { key: 'pageTitle.chat' });
  useEffect(() => {
    if (!userId || !job || job.id !== jobId || loading || error) return;
    markConversationRead(
      { key: job.threadId, job, jobIds: [job.id], archived: false, lastActivityAt: null },
      userId,
    );
  }, [job, jobId, loading, error, userId]);
  useFoldSidebarWhenSandboxStarts(job);

  // Only a task's first read, or a move to another task, draws the outline.
  const outlined = Boolean(opening) || firstRead;
  const { drawn, leaving } = useTaskOutline(jobId, opening, outlined);
  return (
    <>
      {outlined ? null : <AgentJobView jobId={jobId} userId={userId} read={read} />}
      {drawn ? <TaskOpeningView {...drawn} leaving={leaving} /> : null}
    </>
  );
}

/** The conversation, or why there is none to show. */
function AgentJobView({
  jobId,
  userId,
  read: { job, events, threadJobs, history, loading, error, reload },
}: {
  jobId: string;
  userId?: string;
  read: ReturnType<typeof useAgentJob>;
}) {
  const t = useT();
  const failed = error && (!job || job.id !== jobId);
  if ((failed || !job) && isUnknownTaskAddress(`/${jobId}`)) return <NoSuchPage />;
  if (failed) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
          {t('jobPage.loadFailed')}
        </h1>
        <p className="text-sm text-secondary">{error}</p>
        <button type="button" onClick={reload} className="text-sm underline">
          {t('common.retry')}
        </button>
        <Link href="/" className="text-sm font-medium ui-link">
          {t('jobPage.backHome')}
        </Link>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
          {t('jobPage.notFound')}
        </h1>
        <p className="text-sm text-secondary">{t('jobPage.notFoundBody')}</p>
        <Link href="/" className="text-sm font-medium ui-link">
          {t('jobPage.backHome')}
        </Link>
      </div>
    );
  }

  // Keyed on the conversation, so moving to its next turn keeps the open view.
  return (
    <>
      {error && (
        <p role="status" className="px-4 py-2 text-xs text-amber-700 dark:text-amber-300">
          {t('common.refreshFailed')}
          <button type="button" onClick={reload} className="ml-2 underline">
            {t('common.retry')}
          </button>
        </p>
      )}
      <ThreadHistoryButton history={history} />
      <JobDetail
        key={job.threadId}
        job={job}
        userId={userId}
        events={events}
        threadJobs={threadJobs}
        eventsLoading={loading}
        eventsFailed={Boolean(error)}
        onReload={reload}
      />
    </>
  );
}
