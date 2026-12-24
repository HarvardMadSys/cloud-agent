import type { AgentGitWorkspaceApi, AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';

import { toDiffFileDetails, unquoteGitPath } from '../adapt/diff';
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

const viewFiles = new WeakMap<AgentGitWorkspaceApi, AgentDiffFile[]>();

/** The changed files of a full view, by its patch. */
export function fullViewFiles(view: AgentGitWorkspaceApi): AgentDiffFile[] {
  let files = viewFiles.get(view);
  if (files === undefined) {
    files = toDiffFileDetails(view.patch);
    viewFiles.set(view, files);
  }
  return files;
}

/**
 * A full view as the status that counts and names its files. They come from the patch, and
 * from what it had to leave out: the view's own `changes` lack what the task has committed.
 */
export function fullViewStatus(view: AgentGitWorkspaceApi): AgentGitWorkspaceMetadataApi {
  const files = fullViewFiles(view);
  const leftOut = view.left_out ?? [];
  return {
    available: view.available,
    revision: view.revision,
    branch: view.branch,
    changes: [
      ...files.map((file) => ({
        code: deletedByDiff(file) ? 'D ' : 'M ',
        path: file.path,
        from: renamedFrom(file),
      })),
      ...leftOut.map(({ path }) => ({ code: 'M ', path })),
    ],
    change_count: files.length + leftOut.length,
    changes_omitted: false,
    too_large: false,
  };
}

const RENAMED_FROM = 'rename from ';

/** The name a renamed file had. */
function renamedFrom(file: AgentDiffFile): string | undefined {
  const line = file.lines.find(({ text }) => text.startsWith(RENAMED_FROM));
  const name = line?.text.slice(RENAMED_FROM.length);
  return name?.startsWith('"') ? (unquoteGitPath(name.slice(1, -1)) ?? undefined) : name;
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
    ...(changes ?? []).flatMap((change) => change.from ?? []),
  ]);
}
