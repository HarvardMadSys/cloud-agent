// Which addresses reach the task page with an id no task can have.
//
// Next matches every one-segment path that is no other page of the `(agents)`
// group to `[jobId]`, so a mistyped or stale link such as `/pricing` reaches
// the task page too. Signed in, the page then says the task could not be
// loaded; signed out, the session gate used to send the visitor to sign in
// first, and after signing in they landed on a task that does not exist.

/**
 * The `(agents)` group's own one-segment pages, which Next matches before
 * `[jobId]`. `taskAddress.test.ts` holds this to the folders under
 * `src/app/(agents)`.
 */
export const AGENTS_GROUP_PAGES: ReadonlySet<string> = new Set([
  'admin',
  'archived',
  'connected',
  'settings',
]);

/** A task's id as the control plane makes it: `ajob_` and hex (`domain/ids.py`). */
const TASK_ID = /^ajob_[0-9a-f]+$/;

/**
 * Whether `pathname` reaches the task page with an id that is no task's, so
 * the visitor should see that the page was not found.
 */
export function isUnknownTaskAddress(pathname: string): boolean {
  const segments = pathname.split('/').filter(Boolean);
  if (segments.length !== 1) return false;
  const [segment] = segments;
  return !AGENTS_GROUP_PAGES.has(segment) && !TASK_ID.test(segment);
}
