'use client';

import { announceProfileSaved } from '@/lib/api/profileEvents';
import {
  chooseCompanion,
  getCompanions,
  type Companion,
  type CompanionName,
} from '@/lib/api/companions';
import { keptRead } from '@/lib/query/keptRead';
import { accountSession } from './accountResource';
import { announceCompanionChosen } from './companionEvents';
import { cacheUserProfile, lastUserProfile } from './useUserProfile';

/** Every companion as it would look on this account. */
export const companionPictures = keptRead('companions', (signal) => getCompanions(signal));

interface Save {
  next: CompanionName | null;
  /** Whose sign-in it belongs to: one from before is not joined. */
  session: ReturnType<typeof accountSession>;
}

/** The pick to send once the save under way has its answer, by account. */
const saves = new Map<string, Save>();

function show(userId: string, companion: Companion) {
  const profile = lastUserProfile(userId);
  if (profile) cacheUserProfile(userId, { ...profile, ...companion });
}

/**
 * Shows the pick everywhere at once and saves it. Picks made while one is being saved are sent
 * after it, the last one alone, so the account ends with what the reader picked last. When a save
 * fails and no later pick waits, the companion the server has comes back, and `onFailed` says so.
 */
export async function pickCompanion(
  userId: string,
  companion: CompanionName,
  picture: string,
  onFailed: () => void,
): Promise<void> {
  const profile = lastUserProfile(userId);
  if (!profile) return;
  let kept: Companion = {
    companion: profile.companion,
    companion_chosen: profile.companion_chosen,
    companion_data_url: profile.companion_data_url,
  };
  show(userId, { companion, companion_chosen: true, companion_data_url: picture });
  const session = accountSession();
  const underWay = saves.get(userId);
  if (underWay?.session === session) {
    underWay.next = companion;
    return;
  }
  const save: Save = { next: companion, session };
  saves.set(userId, save);
  try {
    while (save.next) {
      const sent = save.next;
      save.next = null;
      try {
        kept = await chooseCompanion(sent);
      } catch (error) {
        // A later pick is still to be sent, and takes this one's place.
        if (!save.next || session !== accountSession()) throw error;
      }
      // Signed out meanwhile: the next account's pages are not this one's to write.
      if (session !== accountSession()) return;
    }
    show(userId, kept);
    const saved = lastUserProfile(userId);
    if (saved) announceProfileSaved(saved);
    announceCompanionChosen(kept.companion);
  } catch {
    if (session !== accountSession()) return;
    show(userId, kept);
    onFailed();
  } finally {
    if (saves.get(userId) === save) saves.delete(userId);
  }
}
