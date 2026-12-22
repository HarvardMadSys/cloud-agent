import { appQueryClient } from '@/lib/query/appQueryClient';

const NEWEST_RUN = ['admin', 'newest-profiling-run'];

// Kept until the account changes, not only for as long as an unused answer is.
appQueryClient.setQueryDefaults(NEWEST_RUN, { gcTime: Infinity });

/**
 * The run that was the newest when this account last read the list of runs, so that a later visit
 * reads its timings and samples beside the list rather than after it. Only the id is kept: a
 * measurement is read again on every visit, and nothing read for a kept run is shown until the list
 * has named it the newest again.
 */
export function keptNewestRun(userId: string | undefined): string | null {
  return (userId && appQueryClient.getQueryData<string>([...NEWEST_RUN, userId])) || null;
}

export function keepNewestRun(userId: string, runId: string) {
  appQueryClient.setQueryData([...NEWEST_RUN, userId], runId);
}
