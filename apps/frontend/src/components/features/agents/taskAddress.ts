/**
 * The `(agents)` group's own one-segment pages, which Next matches before `[jobId]`.
 * `taskAddress.test.ts` holds this to the folders under `src/app/(agents)`.
 */
export const AGENTS_GROUP_PAGES: ReadonlySet<string> = new Set([
  'admin',
  'archived',
  'connected',
  'settings',
  'usage',
]);

/** Whether the router's `segments` below the group are the task route's. */
export function isTaskRoute(segments: string[]): boolean {
  return segments.length === 1 && !AGENTS_GROUP_PAGES.has(segments[0]);
}

/** A task's id as the control plane makes it (`domain/ids.py`). */
const TASK_ID = /^ajob_[0-9a-f]+$/;

/**
 * The address of a task page that no task has: ids are longer (`new_id`). The route answers alike
 * for every id, so this one stands for the page itself, to load it ahead of a task.
 */
export const TASK_PAGE_ADDRESS = '/ajob_0';

/**
 * Whether `pathname` reaches the task page with an id no task can have. Next matches every other
 * one-segment path to `[jobId]`, so a mistyped link such as `/pricing` lands there too.
 */
export function isUnknownTaskAddress(pathname: string): boolean {
  const segments = pathname.split('/').filter(Boolean);
  if (segments.length !== 1) return false;
  const [segment] = segments;
  return !AGENTS_GROUP_PAGES.has(segment) && !TASK_ID.test(segment);
}
