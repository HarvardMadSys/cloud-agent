'use client';

import dynamic from 'next/dynamic';
import { useEffect, useLayoutEffect, useTransition, type ReactNode } from 'react';
import { usePathname, useRouter, useSelectedLayoutSegments } from 'next/navigation';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { useTaskPageAddress } from '@/components/features/agents/conversation/turnAddress';
import {
  provideSectionNavigation,
  settleSectionOpening,
  useSectionOpening,
  useTaskSinceSection,
} from '@/components/features/agents/sectionOpening';
import { isTaskRoute } from '@/components/features/agents/taskAddress';
import { useTaskAhead, type TaskOpening } from '@/components/features/agents/taskOpening';
import { TASK_SKELETON_DELAY_MS, useSkeleton } from '@/lib/useSkeleton';
import { whenIdle } from '@/lib/whenIdle';
import { DeferredArchiveOutline } from './DeferredArchiveOutline';
import { SectionOutline } from './SectionOutline';

// It draws messages, whose code only a task's page needs otherwise.
const TaskOpeningView = dynamic(
  () =>
    import('@/components/features/agents/job-detail/TaskOpeningView').then(
      (module) => module.TaskOpeningView,
    ),
  { ssr: false },
);

/** A task whose page is on its way, drawn as that page draws it. */
function TaskOutline({ task }: { task: TaskOpening }) {
  const outline = useSkeleton(true, task.jobId, TASK_SKELETON_DELAY_MS);
  useDocumentTitle(task.title || { key: 'pageTitle.chat' });
  return <TaskOpeningView opening={task} {...outline} />;
}

/**
 * The page, or the outline of the section being opened until the router has moved to it. `opening`
 * also ends when another link, Back or Forward takes the router somewhere else.
 */
export function SectionStage({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [opening, start] = useTransition();
  const path = useSectionOpening();
  const opened = useTaskSinceSection();
  const atTask = isTaskRoute(useSelectedLayoutSegments());
  useTaskPageAddress(atTask);
  useEffect(() => whenIdle(() => void DeferredArchiveOutline.load().catch(() => undefined)), []);
  // The task page moves to a task by itself. One it shows at once needs no outline until then.
  const task = atTask && opened?.shown ? null : opened;
  useLayoutEffect(
    () => provideSectionNavigation((href) => start(() => router.push(href))),
    [router],
  );
  const replacedBy = task?.jobId ?? null;
  useLayoutEffect(() => {
    if (!opening) settleSectionOpening();
    else if (replacedBy !== null) settleSectionOpening(replacedBy);
  }, [opening, replacedBy]);
  const ahead = useTaskAhead(usePathname() ?? '', atTask);
  if (!opening) return ahead ? <TaskOutline key={ahead.seq} task={ahead} /> : children;
  if (task) return <TaskOutline key={task.seq} task={task} />;
  return path ? <SectionOutline key={path} path={path} /> : children;
}
