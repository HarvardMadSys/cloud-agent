import type { AgentGitWorkspaceApi, AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';

import { toDiffFileDetails, unquoteGitPath } from '../adapt/diff';
import type { AgentDiffFile, AgentWorkspaceGitChange } from '../types';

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
