import type { FileChangesApi, FileRestoreApi } from '@/lib/api/agents/fileRestores';

/** What a restore does to the files: nothing, but for `changes`. */
export function fileChanges(changes: Partial<FileChangesApi> = {}): FileChangesApi {
  const none = { count: 0, paths: [] };
  return { returns: none, changes: none, goes: none, left_alone: none, ...changes };
}

/** A restore to before `ajob_1`, which changed one file. */
export function fileRestore(overrides: Partial<FileRestoreApi> = {}): FileRestoreApi {
  return {
    id: 'restore-1',
    job_id: 'ajob_1',
    thread_id: 'ajob_1',
    turn_no: 1,
    reverses: null,
    requested_at: '2026-12-27T12:00:00Z',
    finished_at: '2026-12-27T12:00:01Z',
    unknown: false,
    complete: true,
    reversible: true,
    changes: fileChanges({ changes: { count: 1, paths: ['src/main.py'] } }),
    ...overrides,
  };
}
