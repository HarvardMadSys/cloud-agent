import type { SettingPlace } from '@/lib/api/admin';
import { getSettingHistory } from '@/lib/api/adminConfiguration';

import { namesRead } from '../accountNames';
import { adminKept } from '../adminKept';

// Apart from the other reads of settings: Setup has those, and not the words for an account.

/** A page of the values that one setting has had, newest first. */
export const settingHistory = adminKept(
  'setting-history',
  async (signal, place: SettingPlace, limit: number, before: number | null) => {
    const page = { limit, before: before ?? undefined };
    const { changes, next_before } = await getSettingHistory(place, page, signal);
    // A time stands after each name.
    await namesRead(changes.map(({ by }) => by?.actor_account_id));
    return { changes, next_cursor: next_before };
  },
);
