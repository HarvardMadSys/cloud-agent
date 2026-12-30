'use client';

import { useT } from '@/components/providers';
import { PaneHeader } from '@/components/ui/PaneHeader';
import { ScrollArea } from '@/components/ui/ScrollArea';
import type { ActivityOverview } from './activityOverview';
import type { ActivityTask } from './toolActivity';
import { DeferredActivityList } from './DeferredActivityList';
import { activityTitle } from './ToolActivityDetails';

export function ActivityIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.8}
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="m4 6 1.5 1.5L8 5M11 6h9m-16 6 1.5 1.5L8 11m3 1h9m-16 6 1.5 1.5L8 17m3 1h9"
      />
    </svg>
  );
}

/** At most this many to-dos get a segment each; a longer list reads as one bar. */
const MAX_SEGMENTS = 24;

function TodoProgress({ tasks }: { tasks: readonly ActivityTask[] }) {
  const done = tasks.filter((task) => task.status === 'completed').length;
  const each = tasks.length <= MAX_SEGMENTS;
  return (
    <div aria-hidden="true" className="flex gap-[3px] px-4">
      {each ? (
        tasks.map((task, index) => (
          <span
            key={`${task.id ?? index}:${index}`}
            className={`h-0.5 min-w-0 flex-1 rounded-full ${
              task.status === 'completed'
                ? 'bg-status-success-mark'
                : task.status === 'in_progress'
                  ? 'bg-status-info-mark'
                  : 'bg-border'
            }`}
          />
        ))
      ) : (
        <span className="h-0.5 flex-1 overflow-hidden rounded-full bg-border">
          <span
            className="block h-full rounded-full bg-status-success-mark"
            style={{ width: `${(done / tasks.length) * 100}%` }}
          />
        </span>
      )}
    </div>
  );
}

export function ActivityWindow({
  kind,
  overview,
  turnNo,
  attemptNo,
  onClose,
  openSubagentKey,
  onOpenSubagent,
}: {
  kind: 'todos' | 'subagents';
  overview: ActivityOverview;
  turnNo: number;
  attemptNo: number;
  onClose: () => void;
  openSubagentKey?: string | null;
  onOpenSubagent: (key: string) => void;
}) {
  const t = useT();
  const tasks = overview.taskActivity?.tasks ?? [];
  if (kind === 'subagents' && overview.subagents.length === 0) return null;

  const name = t(`activityWindow.name.${kind}`);
  const listTitle = t(kind === 'todos' ? 'activityWindow.tasks' : 'activityWindow.subagents');
  const title =
    kind === 'todos' && overview.taskActivity
      ? activityTitle(t, overview.taskActivity.title)
      : listTitle;
  const completed = tasks.filter((task) => task.status === 'completed').length;
  // The bar of what is done stands in the place of the rule.
  const progress = kind === 'todos' && tasks.length > 0;

  return (
    <>
      <PaneHeader
        title={title}
        count={
          kind === 'todos' ? (
            <>
              <span aria-hidden="true">
                {t('toolActivity.tasksProgress', { completed, total: tasks.length })}
              </span>
              <span className="sr-only">
                {t('toolActivity.tasksDone', { completed, total: tasks.length })}
              </span>
            </>
          ) : (
            overview.subagents.length
          )
        }
        meta={`${t('turnNavigation.turn', { turn: turnNo })}${
          attemptNo > 0 ? ` · ${t('turnNavigation.attempt', { attempt: attemptNo })}` : ''
        }`}
        ruled={!progress}
        close={{ label: t('activityWindow.close', { name }), onClick: onClose }}
      />
      {progress ? <TodoProgress tasks={tasks} /> : null}
      <ScrollArea
        label={t('activityWindow.details', { title: listTitle })}
        className="flex-1 overflow-x-hidden"
      >
        <DeferredActivityList {...{ kind, overview, openSubagentKey, onOpenSubagent }} />
      </ScrollArea>
    </>
  );
}
