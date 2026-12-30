import { getAdminConversation, getAdminConversations } from '@/lib/api/adminConversations';
import {
  getAdminAttemptTrajectory,
  getAdminRun,
  getAdminRunCounts,
  getAdminRuns,
  type AdminRunCountFilters,
  type AdminRunFilters,
} from '@/lib/api/adminRuns';

import { namesRead } from '../accountNames';
import { adminKept } from '../adminKept';
import { selectionKey } from './selectionKey';

/** Activity's first rows. `days` is as `usage` takes it. */
export const sessions = adminKept(
  'sessions',
  async (signal, _days: number | string | null, filters: AdminRunFilters) => {
    const page = await getAdminConversations(filters, signal);
    return { ...page, read_at: Date.now() };
  },
  selectionKey,
);
export const turns = adminKept(
  'turns',
  async (signal, _days: number | string | null, filters: AdminRunFilters) => {
    const page = await getAdminRuns(filters, signal);
    return { ...page, read_at: Date.now() };
  },
  selectionKey,
);
export const turnCounts = adminKept(
  'turn-counts',
  (signal, _days: number | null, filters: AdminRunCountFilters) =>
    getAdminRunCounts(filters, signal),
  selectionKey,
);
export const session = adminKept(
  'session',
  async (signal, id: string, filters: AdminRunFilters) => {
    const answer = await getAdminConversation(id, filters, signal);
    await namesRead([answer.conversation.user_id]);
    return answer;
  },
);
export const turn = adminKept('turn', async (signal, id: string) => {
  const answer = await getAdminRun(id, signal);
  await namesRead([answer.run.user_id]);
  return answer;
});
export const attemptTrajectory = adminKept(
  'attempt-trajectory',
  (signal, jobId: string, attemptId: number) => getAdminAttemptTrajectory(jobId, attemptId, signal),
);
