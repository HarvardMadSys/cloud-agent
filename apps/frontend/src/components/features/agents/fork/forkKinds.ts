import type { AgentJobApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';

/**
 * What is made of a task: a Fork or an Edit & rewind gets a copy of its files, `join` is another
 * chat on the same ones.
 */
export type ForkKind = 'fork' | 'rewind' | 'join';

/** The title of the dialog that asks before each. */
export const FORK_TITLES = {
  fork: 'fork.dialog.forkTitle',
  rewind: 'fork.dialog.rewindTitle',
  join: 'fork.dialog.joinTitle',
} as const satisfies Record<ForkKind, TranslationKey>;

/**
 * The files a copy gets: `then`, those saved before the run after the chosen one, or those of now,
 * because no run came after it (`latest`) or none were saved (`unsaved`).
 */
export type CopiedFiles = 'then' | 'latest' | 'unsaved';

/** What a copy after `anchorJobId` can get, by the first later run that began. */
export function copiedFiles(
  runs: readonly Pick<AgentJobApi, 'id' | 'files_saved' | 'started_at' | 'forked_from_job_id'>[],
  anchorJobId: string,
): CopiedFiles {
  const anchor = runs.findIndex((run) => run.id === anchorJobId);
  // A run copied from another chat began there.
  const later = runs
    .slice(anchor + 1)
    .find((run) => run.started_at ?? run.forked_from_job_id ?? run.files_saved != null);
  if (anchor < 0 || !later) return 'latest';
  return later.files_saved ? 'then' : 'unsaved';
}
