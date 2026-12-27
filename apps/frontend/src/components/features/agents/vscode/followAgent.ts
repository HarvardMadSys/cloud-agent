import { getAgentJobThread } from '@/lib/api/agents';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { isBusyJob, latestJob } from '../conversationJob';

/** How often the page asks whether the agent is at work, and then reads its changes. */
const FOLLOW_MS = 5000;

/**
 * Reads the workspace again while the agent works, and once after a turn, also one that ran while
 * the page was hidden. Between turns only the newest turn's row is read, so that an open page does
 * not keep an idle sandbox up.
 */
export function followAgent(jobId: string, refresh: () => Promise<void>): () => void {
  let read = '';
  return pollWhileVisible(async () => {
    const turn = latestJob((await getAgentJobThread(jobId, { limit: 1 }))?.jobs ?? []);
    if (!turn) return FOLLOW_MS;
    const now = `${turn.turn_no}:${turn.revision}`;
    if (isBusyJob(turn) || now !== read) await refresh();
    read = now;
    return FOLLOW_MS;
  });
}
