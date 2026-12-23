import type { UserProfile } from '@/lib/api/userProfile';
import { cutText } from '@/lib/cutText';

export type ProfileNames = Pick<UserProfile, 'first_name' | 'last_name'>;

/** The longest First or Last name the server keeps (`UpdateProfile` in the backend). */
export const PROFILE_NAME_MAX_LENGTH = 100;

/** The name saved in My settings; empty when neither part is set. */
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
 * What the app calls the account: the name saved in My settings, else the sign-up name, else how
 * it signs in.
 */
export function accountDisplayName(
  profile: Pick<UserProfile, 'first_name' | 'last_name'> | null | undefined,
  signUpName: string | null | undefined,
  signedInAs: string,
): string {
  return profileName(profile) || signUpName?.trim() || signedInAs;
}

/** A full name as First and Last: its first word is First and the rest is Last. */
export function splitName(name: string | null | undefined): ProfileNames {
  const [first = '', ...rest] = name?.trim().split(/\s+/) ?? [];
  const fit = (part: string) => cutText(part, PROFILE_NAME_MAX_LENGTH).trimEnd();
  return { first_name: fit(first), last_name: fit(rest.join(' ')) };
}

/**
 * The names My settings → Profile starts from: the saved ones, else the sign-up name split in two.
 */
export function formNames(
  profile: ProfileNames,
  signUpName: string | null | undefined,
): ProfileNames {
  if (!profileName(profile)) return splitName(signUpName);
  return { first_name: profile.first_name, last_name: profile.last_name };
}
