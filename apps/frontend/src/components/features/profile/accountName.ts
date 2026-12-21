// One name for the signed-in account, wherever the app shows who it is: the
// account menu, the Account page's header and My settings.

import type { UserProfile } from '@/lib/api/userProfile';

/** The name saved in My settings, First and Last as one; empty when neither is set. */
export function profileName(
  profile: Pick<UserProfile, 'first_name' | 'last_name'> | null | undefined,
): string {
  if (!profile) return '';
  return [profile.first_name, profile.last_name]
    .map((part) => part.trim())
    .filter(Boolean)
    .join(' ');
}

/**
 * What the app calls the account: the name saved in My settings, else the name
 * given at sign-up (`user_name`), else `signedInAs`, how it signs in (its email,
 * login name or phone). The profile's name is the one its owner can change, so
 * it comes first; the sign-up name stands in until one is saved.
 */
export function accountDisplayName(
  profile: Pick<UserProfile, 'first_name' | 'last_name'> | null | undefined,
  signUpName: string | null | undefined,
  signedInAs: string,
): string {
  return profileName(profile) || signUpName?.trim() || signedInAs;
}
