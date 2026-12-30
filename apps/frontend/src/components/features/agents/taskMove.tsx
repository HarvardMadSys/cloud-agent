'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, type ComponentProps, type MouseEvent } from 'react';
import { COMPACT_QUERY } from '@/lib/phoneQuery';
import { useAgentReads } from './AgentReadProvider';
import { onTaskPage, showTask, showTurnOnPage, taskPath } from './conversation/turnAddress';
import { settleSectionOpening } from './sectionOpening';
import { openTask, restLeft } from './taskOpening';

/** A task to go to, with what is known of it before its page has read it. */
export interface TaskTarget {
  jobId: string;
  /** Without it, a conversation last seen at an earlier turn is not recognised. */
  threadId?: string;
  title?: string;
  repo?: string | null;
}

/** A click that a link follows in this tab: the primary button, no modifier. */
export function opensHere(event: MouseEvent<HTMLElement>): boolean {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

/**
 * Starts a move to a task: the task's reads begin, and the page being left and the sidebar show
 * where it goes. On the task page it is then done, and the answer is true. From any other page the
 * caller's link or the router goes on to the task's route.
 *
 * On the task page the router must not. After a move in place it still holds the first task's
 * segment, so it would ask for the route and mount even the task on screen again.
 */
export function useTaskMove(): (to: TaskTarget) => boolean {
  const reads = useAgentReads();
  return useCallback(
    ({ jobId, threadId, title = '', repo }) => {
      if (showTurnOnPage(jobId, threadId)) return true;
      // Back to the page still shown, from a section on its way.
      if (window.location.pathname === taskPath(jobId)) settleSectionOpening();
      else {
        if (threadId !== undefined) reads.shownTasks.addTurn(threadId, jobId);
        const shown = reads.shownTasks.get(jobId) !== undefined;
        // In a narrow window the list has left a strip of the page, which comes back as the task.
        const ahead = !onTaskPage() && window.matchMedia?.(COMPACT_QUERY).matches;
        openTask({ jobId, title, repo, shown, ahead });
        // The page of one it has a copy of waits before it reads the task again.
        if (!shown || restLeft() === 0) reads.prefetch(jobId, { opening: true });
      }
      if (!onTaskPage()) return false;
      showTask(jobId);
      return true;
    },
    [reads],
  );
}

/** Goes to a task from code: every move that is not a link's. */
export function useGoToTask(): (to: TaskTarget) => void {
  const router = useRouter();
  const move = useTaskMove();
  return useCallback(
    (to) => {
      if (!move(to)) router.push(taskPath(to.jobId));
    },
    [move, router],
  );
}

/** A link to a task, where the page it is on can be a task's. */
export function TaskLink({
  to,
  onClick,
  ...props
}: Omit<ComponentProps<typeof Link>, 'href' | 'prefetch'> & { to: TaskTarget }) {
  const move = useTaskMove();
  return (
    <Link
      {...props}
      href={taskPath(to.jobId)}
      // The route holds nothing of the task, and a move in place does not ask for it.
      prefetch={false}
      onClick={(event) => {
        onClick?.(event);
        if (opensHere(event) && move(to)) event.preventDefault();
      }}
    />
  );
}
