import { getGitHubTokens } from '@/lib/api/accountAdmin';
import type { SettingPlace } from '@/lib/api/admin';
import { getConfiguration, getRecentSaves, getSettingHistory } from '@/lib/api/adminConfiguration';

import { adminKept } from '../adminKept';

/** The settings pages with their values. */
export const configuration = adminKept('configuration', (signal) => getConfiguration(signal));
/** How many saves All settings opens with. */
export const RECENT_SAVES = 6;
/** The records to read for them: a save has one for each document that it changed, at most 3. */
export const RECENT_RECORDS = 3 * RECENT_SAVES;
/** The newest saves of one of their documents, or of all. */
export const recentSaves = adminKept(
  'recent-saves',
  (signal, limit: number, document: string | null) =>
    getRecentSaves(limit, document ?? undefined, signal),
);
/** A page of the values that one setting has had, newest first. */
export const settingHistory = adminKept(
  'setting-history',
  async (signal, place: SettingPlace, limit: number, before: number | null) => {
    const page = { limit, before: before ?? undefined };
    const { changes, next_before } = await getSettingHistory(place, page, signal);
    return { changes, next_cursor: next_before };
  },
);
/** How many users have a GitHub token saved. */
export const gitHubTokens = adminKept('github-tokens', (signal) => getGitHubTokens(signal));
