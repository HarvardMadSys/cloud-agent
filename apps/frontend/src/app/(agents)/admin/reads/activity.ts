import { getAdminConversation, getAdminConversations } from '@/lib/api/adminConversations';
import {
  getAdminAttemptResources,
  getAdminRun,
  getAdminRuns,
  type AdminRunFilters,
} from '@/lib/api/adminRuns';

import { adminKept } from '../adminKept';
import { selectionKey } from './selectionKey';

/** Activity's first rows. `days` is as `usage` takes it. */
export const sessions = adminKept(
  'sessions',
  (signal, _days: number | null, filters: AdminRunFilters) =>
    getAdminConversations(filters, signal),
  selectionKey,
);
export const turns = adminKept(
  'turns',
  (signal, _days: number | null, filters: AdminRunFilters) => getAdminRuns(filters, signal),
  selectionKey,
);
export const session = adminKept('session', (signal, id: string, filters: AdminRunFilters) =>
  getAdminConversation(id, filters, signal),
);
export const turn = adminKept('turn', (signal, id: string) => getAdminRun(id, signal));
export const attemptResources = adminKept(
  'attempt-resources',
  (signal, jobId: string, attemptId: number) => getAdminAttemptResources(jobId, attemptId, signal),
);
