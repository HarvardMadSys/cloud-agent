import type { AgentJob } from './types';

/**
 * The projects of the task list as the sidebar last read them, undefined until it has. Kept so
 * that nothing asks the server for them a second time (`composer/nimbo/useTaskList.ts`). The
 * sidebar is drawn anew for each account, so they are never another account's.
 */
export const taskList: {
  projects?: readonly { task_count: number; last_activity_at?: string | null }[];
  /** Called when they have changed. */
  changed?: () => void;
  /** Archives a task from its own page, which a phone shows without the list. */
  archive?: (job: AgentJob) => void;
  /** Asks before it deletes the task for good. */
  remove?: (job: AgentJob) => void;
} = {};
