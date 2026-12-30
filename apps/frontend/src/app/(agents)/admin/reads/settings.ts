import { getGitHubTokenUsers } from '@/lib/api/accountAdmin';
import type { SettingPlace } from '@/lib/api/admin';
import {
  getConfiguration,
  getRecentSaves,
  getSettingHistory,
  type Configuration,
} from '@/lib/api/adminConfiguration';

import { adminKept } from '../adminKept';

/** The settings pages with their values. */
export const configuration = adminKept('configuration', (signal) => getConfiguration(signal));
/** What is set on a server's own page. A control plane from before that page has none. */
export const settingsOfOneServer = ({ server, lease }: Partial<Configuration>) =>
  [...(server ?? []), ...(lease ?? [])].flatMap(({ settings }) => settings);
/** How many saves All settings opens with. */
export const RECENT_SAVES = 6;
/** The records to read for them: a save has one for each document it changed, seldom over 3. */
export const RECENT_RECORDS = 3 * RECENT_SAVES;
/** The newest saves of one of their documents, or of all. */
export const recentSaves = adminKept(
  'recent-saves',
  (signal, limit: number, document: string | null) =>
    getRecentSaves(limit, document ?? undefined, signal),
);
/** How many users have a GitHub token saved. */
export const gitHubTokenUsers = adminKept('github-token-users', (signal) =>
  getGitHubTokenUsers(signal),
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
