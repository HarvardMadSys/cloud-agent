import { getAdminAttemptStages } from '@/lib/api/adminRuns';
import {
  getAdminStartups,
  getAdminStartupSummary,
  type StartupFilters,
  type StartupListFilters,
} from '@/lib/api/adminStartups';

import { adminKept } from '../adminKept';

/** The last so many days, counted back from each read, or else the window between two ends. */
export interface StartupRange {
  days: number | null;
  since: string | null;
  until: string | null;
}

const DAY_MS = 86_400_000;

function windowOf({ days, since, until }: StartupRange) {
  if (days === null) return { since: since ?? undefined, until: until ?? undefined };
  const now = Date.now();
  return {
    since: new Date(now - days * DAY_MS).toISOString(),
    until: new Date(now).toISOString(),
  };
}

/**
 * It adds up every startup of the range, so it is not read ahead. Without a `summary` the range has
 * too many of them.
 */
export const startupSummary = adminKept(
  'startup-summary',
  async (signal, range: StartupRange, filters: StartupFilters) => ({
    summary: await getAdminStartupSummary({ ...windowOf(range), ...filters }, signal),
    read_at: Date.now(),
  }),
);

/** Without a range, those that the filters name, of any time. A cursor holds its window. */
export const startups = adminKept(
  'startups',
  async (
    signal,
    range: StartupRange | null,
    filters: StartupListFilters,
    cursor: string | null,
  ) => {
    const from = cursor === null ? range && windowOf(range) : { cursor };
    return { ...(await getAdminStartups({ ...from, ...filters }, signal)), read_at: Date.now() };
  },
);

/** Null for a run that no startup was recorded of. */
export const startup = adminKept('startup', async (signal, attempt_id: number) => {
  const { startups } = await getAdminStartups({ attempt_id }, signal);
  return { startup: startups[0] ?? null };
});

export const startupStages = adminKept(
  'startup-stages',
  (signal, jobId: string, attemptId: number) => getAdminAttemptStages(jobId, attemptId, signal),
);

/** The most that one page has. A turn has one for each of its runs. */
const RUNS_OF_A_TURN = 200;
/** The startup of every run of a turn. */
export const turnStartups = adminKept('turn-startups', (signal, job_id: string) =>
  getAdminStartups({ job_id, limit: RUNS_OF_A_TURN }, signal),
);
