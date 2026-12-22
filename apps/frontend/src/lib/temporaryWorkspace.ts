// A temporary workspace is a conversation without a repository (`repo: null` in the API). Inside
// the app it is keyed like a project under this reserved key, which cannot be a repository name;
// every request translates it back with `apiRepo`.

export const TEMPORARY_WORKSPACE = ':temporary';

export function isTemporaryWorkspace(repo: string | null | undefined): boolean {
  return repo === null || repo === TEMPORARY_WORKSPACE;
}

export function projectKey(repo: string | null): string {
  return repo ?? TEMPORARY_WORKSPACE;
}

export function apiRepo(key: string): string | null {
  return key === TEMPORARY_WORKSPACE ? null : key;
}
