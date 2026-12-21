// One name for the signed-in account, wherever the app shows who it is: the
// account menu, the Account page's header and My settings.

import type { UserProfile } from '@/lib/api/userProfile';

export type ProfileNames = Pick<UserProfile, 'first_name' | 'last_name'>;

/** The longest First or Last name the server keeps (`UpdateProfile` in the backend). */
export const PROFILE_NAME_MAX_LENGTH = 100;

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

/**
 * A full name as First and Last: its first word is First and the rest is Last.
 * A name of one word, or one written without spaces, is all First. Each part
 * is cut to the longest the server keeps.
 */
export function splitName(name: string | null | undefined): ProfileNames {
  const [first = '', ...rest] = name?.trim().split(/\s+/) ?? [];
  const fit = (part: string) => part.slice(0, PROFILE_NAME_MAX_LENGTH).trimEnd();
  return { first_name: fit(first), last_name: fit(rest.join(' ')) };
}

/**
 * The names My settings → Profile starts from: the saved ones, or while
 * neither is saved, the sign-up name split in two, which is the name the app
 * already shows for the account.
 */
export function formNames(
  profile: ProfileNames,
  signUpName: string | null | undefined,
): ProfileNames {
  if (!profileName(profile)) return splitName(signUpName);
  return { first_name: profile.first_name, last_name: profile.last_name };
}
