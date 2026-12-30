import { hashKey, type QueryKey } from '@tanstack/react-query';

import { getAgentJobUsage, type AgentJobUsageApi } from '@/lib/api/agents';
import { appQueryClient } from '@/lib/query/appQueryClient';

import { isOlderUsage } from './pushedRecords';

type Usage = AgentJobUsageApi | null;

/**
 * A turn's usage (`/v1/agent/jobs/{id}/usage`) as the conversation and its run panel both show it.
 * The answers are in the app's query cache, so the two views share one read and each shows what the
 * other read or was pushed.
 */
export interface JobUsageReads {
  /** What is kept for the job, or undefined while nothing is. */
  kept: (jobId: string) => Usage | undefined;
  /**
   * Keeps `next` unless what is kept is newer, and returns what is kept: a read and a push can
   * arrive in any order.
   */
  keep: (jobId: string, next: Usage) => Usage;
  /**
   * Reads the job's usage and returns what is kept after it. A reader that comes while a read is
   * under way joins it; the request is cancelled once every reader's `signal` has aborted.
   */
  read: (jobId: string, signal: AbortSignal) => Promise<Usage>;
  /** Calls `onKept` with each answer kept for the job, read or pushed. */
  watch: (jobId: string, onKept: (usage: Usage) => void) => () => void;
  /** Once the scope ends: nothing kept for it is shown again. */
  end: () => void;
}

const NAME = 'job-usage';

/** Outside a signed-in owner's shell nothing is kept, and each read asks the server. */
export const UNKEPT_JOB_USAGE: JobUsageReads = {
  kept: () => undefined,
  keep: (_jobId, next) => next,
  read: (jobId, signal) => getAgentJobUsage(jobId, signal),
  watch: () => () => {},
  end: () => {},
};

let scopes = 0;

/** The usage kept for one owner's shell; another owner's shell gets its own. */
export function createJobUsageReads(): JobUsageReads {
  const scope = (scopes += 1);
  const keyOf = (jobId: string): QueryKey => [NAME, scope, jobId];
  // No view watches an answer while its panel is closed, which may be for hours.
  appQueryClient.setQueryDefaults([NAME], { gcTime: Infinity });

  /** How many readers wait on the read under way, by key. */
  const readers = new Map<string, number>();
  /**
   * How many usages were pushed without a version, by key: a read that left before one is taken to
   * be older than it.
   */
  const unversioned = new Map<string, number>();

  const kept = (jobId: string) => appQueryClient.getQueryData<Usage>(keyOf(jobId));

  const newer = (jobId: string, next: Usage): Usage => {
    const known = kept(jobId);
    return next && known && isOlderUsage(next, known) ? known : next;
  };

  const keep = (jobId: string, next: Usage) => {
    if (next && !next.version) {
      const id = hashKey(keyOf(jobId));
      unversioned.set(id, (unversioned.get(id) ?? 0) + 1);
    }
    return appQueryClient.setQueryData<Usage>(keyOf(jobId), newer(jobId, next)) ?? null;
  };

  const load = async (jobId: string, signal: AbortSignal): Promise<Usage> => {
    const id = hashKey(keyOf(jobId));
    const pushedBefore = unversioned.get(id);
    const answer = await getAgentJobUsage(jobId, signal);
    // A usage pushed while this read was on its way is the newer one.
    if (unversioned.get(id) !== pushedBefore) return kept(jobId) ?? answer;
    return newer(jobId, answer);
  };

  const read = async (jobId: string, signal: AbortSignal): Promise<Usage> => {
    const queryKey = keyOf(jobId);
    const id = hashKey(queryKey);
    readers.set(id, (readers.get(id) ?? 0) + 1);
    let waiting = true;
    const leave = () => {
      if (!waiting) return;
      waiting = false;
      const left = (readers.get(id) ?? 1) - 1;
      if (left > 0) readers.set(id, left);
      else readers.delete(id);
      // The last reader has gone: nothing waits on the answer.
      if (left === 0 && signal.aborted) {
        void appQueryClient.cancelQueries({ queryKey, exact: true });
      }
    };
    signal.addEventListener('abort', leave, { once: true });
    try {
      return await appQueryClient.fetchQuery({
        queryKey,
        queryFn: ({ signal: request }) => load(jobId, request),
        staleTime: 0,
        // Offline, a read fails at once and is not left waiting.
        networkMode: 'always',
      });
    } finally {
      signal.removeEventListener('abort', leave);
      leave();
    }
  };

  const watch = (jobId: string, onKept: (usage: Usage) => void) => {
    const id = hashKey(keyOf(jobId));
    return appQueryClient.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'success') return;
      if (event.query.queryHash === id) onKept(event.query.state.data as Usage);
    });
  };

  return {
    kept,
    keep,
    read,
    watch,
    end: () => {
      readers.clear();
      unversioned.clear();
      appQueryClient.removeQueries({ queryKey: [NAME, scope] });
    },
  };
}
