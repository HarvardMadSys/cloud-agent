import type { AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';

import type { AgentDiffFile, AgentJob, AgentWorkspaceGitChange } from '../types';

export interface WorkspaceGitOptions {
  gitMetadata?: AgentGitWorkspaceMetadataApi | null;
  gitMetadataPending?: boolean;
}

type WorkspaceGitProjection = Pick<AgentJob, 'diffFiles'> &
  Partial<
    Pick<
      AgentJob,
      | 'workspaceChangeCount'
      | 'workspaceGitChanges'
      | 'workspaceGitRevision'
      | 'workspaceGitMetadataPending'
      | 'workspaceGitMetadataFailed'
      | 'workspaceGitAvailable'
      | 'workspaceGitTooLarge'
    >
  >;

// The adapter projects the job again for every streamed event, and the workspace panels redraw only
// when a field is a new object, so one status read keeps one list of paths.
const changedPathLists = new WeakMap<AgentWorkspaceGitChange[], string[]>();
const NO_CHANGED_PATHS: string[] = [];

export function changedPaths(changes: AgentWorkspaceGitChange[] | undefined): string[] {
  if (!changes) return NO_CHANGED_PATHS;
  let paths = changedPathLists.get(changes);
  if (paths === undefined) {
    paths = [...new Set(changes.map((change) => change.path))];
    changedPathLists.set(changes, paths);
  }
  return paths;
}

/** The workspace's Git status as the job's fields. */
export function workspaceGitProjection(options: WorkspaceGitOptions): WorkspaceGitProjection {
  const metadata = options.gitMetadata;
  return {
    diffFiles: changedPaths(metadata?.changes),
    ...(metadata ? { workspaceGitChanges: metadata.changes } : {}),
    ...(metadata?.revision ? { workspaceGitRevision: metadata.revision } : {}),
    ...(options.gitMetadataPending ? { workspaceGitMetadataPending: true } : {}),
    ...(metadata === null ? { workspaceGitMetadataFailed: true } : {}),
    ...(metadata ? { workspaceGitAvailable: metadata.available } : {}),
    ...(metadata?.changes_omitted ? { workspaceChangeCount: metadata.change_count } : {}),
    ...(metadata?.too_large ? { workspaceGitTooLarge: true } : {}),
  };
}

/** How many files the workspace changed, as the last read of it says. */
export function changedFileCount(
  job: Pick<AgentJob, 'diffFiles' | 'workspaceChangeCount'>,
): number {
  return job.workspaceChangeCount ?? job.diffFiles.length;
}

/** `changedFileCount`, or `undefined` until a read has answered, or when it failed. */
export function knownChangeCount(
  job: Pick<
    AgentJob,
    | 'diffFiles'
    | 'workspaceChangeCount'
    | 'workspaceGitMetadataPending'
    | 'workspaceGitMetadataFailed'
  >,
): number | undefined {
  const unread = job.workspaceGitMetadataPending || job.workspaceGitMetadataFailed;
  return unread ? undefined : changedFileCount(job);
}

function deletedByDiff(file: AgentDiffFile): boolean {
  let deleted = false;
  for (const line of file.lines) {
    if (line.text.startsWith('deleted file mode ')) deleted = true;
    else if (line.text.startsWith('new file mode ')) deleted = false;
  }
  return deleted;
}

/** Paths a live-workspace read cannot return because the status says they were deleted. */
export function deletedWorkspacePaths(
  details: AgentDiffFile[] | undefined,
  changes: AgentWorkspaceGitChange[] | undefined,
): Set<string> {
  return new Set([
    ...(details ?? []).filter(deletedByDiff).map((entry) => entry.path),
    ...(changes ?? []).filter((change) => change.code.includes('D')).map((change) => change.path),
  ]);
}
