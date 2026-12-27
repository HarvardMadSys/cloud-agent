'use client';

import { useMemo, useSyncExternalStore } from 'react';
import { taskList } from '../../taskList';

const readers = new Set<() => void>();

function subscribe(reader: () => void): () => void {
  readers.add(reader);
  taskList.changed = () => readers.forEach((changed) => changed());
  return () => readers.delete(reader);
}

export interface TaskListFacts {
  /**
   * The tasks in the list. Archived and deleted tasks are not counted, so the account has started
   * at least this many.
   */
  count: number;
  /** When a task in the list last moved (epoch milliseconds), or -Infinity with none. */
  activeAt: number;
}

/** What the sidebar's read of the task list says, undefined until it has answered. */
export function useTaskList(): TaskListFacts | undefined {
  const projects = useSyncExternalStore(
    subscribe,
    () => taskList.projects,
    () => undefined,
  );
  return useMemo(
    () =>
      projects && {
        count: projects.reduce((sum, project) => sum + project.task_count, 0),
        activeAt: Math.max(
          -Infinity,
          ...projects
            .map(({ last_activity_at: at }) => (at ? Date.parse(at) : NaN))
            .filter(isFinite),
        ),
      },
    [projects],
  );
}
