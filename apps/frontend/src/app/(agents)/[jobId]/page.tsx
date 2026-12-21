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
import { useAgentJob } from '@/components/features/agents/useAgentJob';

export default function AgentJobPage() {
  // Moving to another turn replaces the address within this mounted
  // conversation (`showTurn`). Next synchronizes usePathname with that URL;
  // useParams still describes the original route segment until a full router
  // navigation happens.
  const pathname = usePathname();
  const jobId = pathname?.split('/').filter(Boolean).at(-1) ?? '';
  const { state } = useAuth();
  const userId = state.user?.id;
  return <AgentJobContent key={userId ?? 'signed-out'} jobId={jobId} userId={userId} />;
}

function AgentJobContent({ jobId, userId }: { jobId: string; userId?: string }) {
  const t = useT();
  // An address can name an earlier turn of its conversation: a bookmark, a link
  // copied before a follow-up, or a tab that did not move on. The page shows the
  // conversation, so it opens the newest turn, keeping the query (`?view=`).
  const { job, events, threadJobs, history, loading, error, reload } = useAgentJob(jobId, {
    onNewerTurn: showTurn,
  });
  const firstRead = loading && !job;
  // The task being opened, from the sidebar or after Run, in place of this
  // page's conversation: see `useShownTaskOpening`.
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

  // Keep the conversation visible while fetching its next turn: only a task's
  // first read, or a move to another task, draws the outline. This also
  // requires keeping the route mounted when submitting a follow-up.
  if (opening || firstRead) return <TaskOpeningView opening={opening} />;

  if (error && (!job || job.id !== jobId)) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
          {t('jobPage.loadFailed')}
        </h1>
        <p className="text-sm text-gray-500 dark:text-gray-400">{error}</p>
        <button type="button" onClick={reload} className="text-sm underline">
          {t('common.retry')}
        </button>
        <Link
          href="/"
          className="text-sm font-medium text-crimson dark:text-crimson-light hover:underline"
        >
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
        <p className="text-sm text-gray-500 dark:text-gray-400">{t('jobPage.notFoundBody')}</p>
        <Link
          href="/"
          className="text-sm font-medium text-crimson dark:text-crimson-light hover:underline"
        >
          {t('jobPage.backHome')}
        </Link>
      </div>
    );
  }

  // Keyed on the *conversation*, not the turn. The per-turn state this used
  // to reset by remounting is reset by an effect in JobDetail instead, so
  // moving to the next turn of a thread no longer throws away the view the
  // reader is looking at — including which tab they had open.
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
        onReload={reload}
      />
    </>
  );
}
