// A temporary workspace is a conversation without a repository (`repo: null` in the API). Inside
// the app it is keyed like a project under this reserved key, which cannot be a repository name;
// every request translates it back with `apiRepo`.

export const TEMPORARY_WORKSPACE = ':temporary';

/**
 * The empty commit that every temporary workspace starts from, `TEMPORARY_WORKSPACE_BASE_SHA` in
 * `cloud_agent_shared/git/temporary_workspace.py`. Its date is made up, so that its id is the same
 * everywhere. No other commit has the id, whatever its author, message or date.
 */
export const TEMPORARY_WORKSPACE_COMMIT = '77bbec2039abcd5c7663078db4f90f3c860a751a';

export function isTemporaryWorkspace(repo: string | null | undefined): boolean {
  return repo === null || repo === TEMPORARY_WORKSPACE;
}

export function projectKey(repo: string | null): string {
  return repo ?? TEMPORARY_WORKSPACE;
}

export function apiRepo(key: string): string | null {
  return key === TEMPORARY_WORKSPACE ? null : key;
}

/** One turn of each task among `jobs` that has no repository. */
export function scratchJobIds(jobs: { id: string; repo: string | null | undefined }[]): string[] {
  return jobs.filter((job) => isTemporaryWorkspace(job.repo)).map((job) => job.id);
}
