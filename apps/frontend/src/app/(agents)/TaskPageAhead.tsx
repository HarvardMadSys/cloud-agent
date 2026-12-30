'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';
import { useAgentReads } from '@/components/features/agents/AgentReadProvider';
import { TASK_PAGE_ADDRESS } from '@/components/features/agents/taskAddress';
import { whenIdle } from '@/lib/whenIdle';

/** How many of the tasks shown last have their route asked for ahead. */
const RECENT_ROUTES = 3;

/**
 * Loads what a task page needs that is the same for every task, once the new-task page is idle: the
 * first task opened, or started, otherwise waits for the page's code with this page still on
 * screen. The answer for a route brings its code. After a task has been shown, the code is here,
 * and the routes of the last few are asked for instead, so that going back to one needs nothing
 * from the server.
 */
export function TaskPageAhead() {
  const router = useRouter();
  const { shownTasks } = useAgentReads();
  useEffect(
    () =>
      whenIdle(() => {
        const recent = shownTasks.recent(RECENT_ROUTES).map((jobId) => `/${jobId}`);
        for (const address of recent.length ? recent : [TASK_PAGE_ADDRESS])
          router.prefetch(address);
        // Drawn before the route answers (`SectionStage`).
        void import('@/components/features/agents/job-detail/TaskOpeningView');
      }),
    [router, shownTasks],
  );
  return null;
}
