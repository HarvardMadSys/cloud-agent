'use client';

import { useEffect } from 'react';
import { onProfileSaved } from '@/lib/api/profileEvents';
import { getUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { createAccountResource } from './accountResource';

const profiles = createAccountResource(getUserProfile);

export function cacheUserProfile(userId: string, profile: UserProfile) {
  profiles.write(userId, profile);
}

/** The profile as the app last read or saved it, or null. */
export const lastUserProfile = (userId: string): UserProfile | null => profiles.last(userId);

/** The same, as it changes. Reads nothing itself. */
export const useLastUserProfile = (userId: string): UserProfile | null =>
  profiles.useSnapshot(userId).data;

export function useUserProfile(userId?: string) {
  const { data: profile, loading } = profiles.useResource(userId);

  useEffect(() => {
    if (!userId) return;
    // Another view saved the profile in this tab: take its answer.
    return onProfileSaved((profile) => cacheUserProfile(userId, profile));
  }, [userId]);

  return { profile, loading };
}
