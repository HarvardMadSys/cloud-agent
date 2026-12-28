import type { AgentJobApi } from '@/lib/api/agents';

/**
 * What is made of a task: a Fork or an Edit & rewind gets a copy of its files, `join` is another
 * chat on the same ones.
 */
export type ForkKind = 'fork' | 'rewind' | 'join';

/** The files a copy gets: as its last run left them, or as they are when it is made. */
export type CopiedFiles = 'then' | 'now';

/** What a copy after `anchorJobId` can get, by the first later run that may have changed files. */
export function copiedFiles(
  runs: readonly Pick<AgentJobApi, 'id' | 'state' | 'files_saved'>[],
  anchorJobId: string,
): CopiedFiles {
  const anchor = runs.findIndex((run) => run.id === anchorJobId);
  const later =
    anchor < 0 ? undefined : runs.slice(anchor + 1).find((run) => run.state !== 'queued');
  return !later || later.files_saved ? 'then' : 'now';
}
