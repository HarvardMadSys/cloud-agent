import { getAdminConversation, getAdminConversations } from '@/lib/api/adminConversations';
import {
  getAdminAttemptTrajectory,
  getAdminRun,
  getAdminRunCounts,
  getAdminRuns,
  type AdminRunCountFilters,
  type AdminRunFilters,
} from '@/lib/api/adminRuns';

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
export const session = adminKept('session', (signal, id: string, filters: AdminRunFilters) =>
  getAdminConversation(id, filters, signal),
);
export const turn = adminKept('turn', (signal, id: string) => getAdminRun(id, signal));
export const attemptTrajectory = adminKept(
  'attempt-trajectory',
  (signal, jobId: string, attemptId: number) => getAdminAttemptTrajectory(jobId, attemptId, signal),
);
