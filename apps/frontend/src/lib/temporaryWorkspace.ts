// A temporary workspace is a conversation without a repository (`repo: null, project_id: null` in
// the API). A Named Project (`repo: null, project_id: 'proj_...'`) is keyed under `:project:<id>`.
// Both start with `:` so neither can collide with a GitHub `owner/name` repository.

export const TEMPORARY_WORKSPACE = ':temporary';
export const NAMED_PROJECT_PREFIX = ':project:';

/**
 * The empty commit that every temporary workspace starts from, `TEMPORARY_WORKSPACE_BASE_SHA` in
 * `cloud_agent_shared/git/temporary_workspace.py`. Its date is made up, so that its id is the same
 * everywhere. No other commit has the id, whatever its author, message or date.
 */
export const TEMPORARY_WORKSPACE_COMMIT = '77bbec2039abcd5c7663078db4f90f3c860a751a';

export function namedProjectKey(projectId: string): string {
  return `${NAMED_PROJECT_PREFIX}${projectId}`;
}

export function isNamedProject(key: string | null | undefined): boolean {
  return (
    typeof key === 'string' &&
    key.startsWith(NAMED_PROJECT_PREFIX) &&
    key.length > NAMED_PROJECT_PREFIX.length
  );
}

export function namedProjectId(key: string | null | undefined): string | null {
  return isNamedProject(key) ? key!.slice(NAMED_PROJECT_PREFIX.length) : null;
}

export function isTemporaryWorkspace(repo: string | null | undefined): boolean {
  return repo === null || repo === TEMPORARY_WORKSPACE;
}

export function projectKey(repo: string | null, projectId?: string | null): string {
  if (projectId) return namedProjectKey(projectId);
  return repo ?? TEMPORARY_WORKSPACE;
}

export function apiRepo(key: string): string | null {
  return key === TEMPORARY_WORKSPACE || isNamedProject(key) ? null : key;
}

export function createTarget(key: string): { repo: string | null } | { project_id: string } {
  const projectId = namedProjectId(key);
  return projectId ? { project_id: projectId } : { repo: apiRepo(key) };
}

/** One turn of each task among `jobs` that has no repository. */
export function scratchJobIds(jobs: { id: string; repo: string | null | undefined }[]): string[] {
  return jobs.filter((job) => isTemporaryWorkspace(job.repo)).map((job) => job.id);
}
