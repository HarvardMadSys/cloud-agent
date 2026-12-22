'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useAuth } from '@/components/providers';
import { useT } from '@/components/providers/LocaleProvider';
import { markConversationRead } from '@/components/features/agents/sidebar/useConversationReadState';
import { usePathname } from 'next/navigation';
import { ThreadHistoryButton } from '@/components/features/agents/conversation/ThreadHistoryButton';
import { JobDetail } from '@/components/features/agents/JobDetail';
import { useFoldSidebarWhenSandboxStarts } from '@/components/features/agents/sidebar/sidebarFold';
import { showTurn } from '@/components/features/agents/conversation/turnAddress';
import { TaskOpeningView } from '@/components/features/agents/job-detail/TaskOpeningView';
import { useShownTaskOpening } from '@/components/features/agents/taskOpening';
import { isUnknownTaskAddress } from '@/components/features/agents/taskAddress';
import { useAgentJob } from '@/components/features/agents/useAgentJob';

export default function AgentJobPage() {
  // `showTurn` replaces the address within this mounted conversation: usePathname follows it,
  // while useParams keeps the original segment.
  const pathname = usePathname();
  const jobId = pathname?.split('/').filter(Boolean).at(-1) ?? '';
  const { state } = useAuth();
  const userId = state.user?.id;
  return <AgentJobContent key={userId ?? 'signed-out'} jobId={jobId} userId={userId} />;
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

function AgentJobContent({ jobId, userId }: { jobId: string; userId?: string }) {
  const t = useT();
  // An address can name an earlier turn; the page opens the newest one, keeping the query
  // (`?view=`).
  const { job, events, threadJobs, history, loading, error, reload } = useAgentJob(jobId, {
    onNewerTurn: showTurn,
  });
  const firstRead = loading && !job;
  const opening = useShownTaskOpening(jobId, !firstRead);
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
  if (opening || firstRead) return <TaskOpeningView opening={opening} />;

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
