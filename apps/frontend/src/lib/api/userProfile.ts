import { getJson, jsonRequest, requestJson } from './request';
import { announceProfileSaved } from './profileEvents';

const PROFILE = '/v1/agent/profile';

export interface UserProfile {
  email: string;
  first_name: string;
  last_name: string;
  image_data_url: string | null;
  revision: number;
  /** The account's fixed Pokémon companion, shown when no photo is saved. */
  companion_data_url: string;
}

interface UserProfileUpdate {
  first_name: string;
  last_name: string;
  expected_revision: number;
  /** Omit to keep the saved picture; null removes it. */
  image_data_url?: string | null;
}

export async function getUserProfile(signal?: AbortSignal): Promise<UserProfile> {
  return getJson(PROFILE, signal);
}

export async function saveUserProfile(
  update: UserProfileUpdate,
  signal?: AbortSignal,
): Promise<UserProfile> {
  const saved = await requestJson<UserProfile>(PROFILE, jsonRequest('PATCH', update, signal));
  if (!signal?.aborted) announceProfileSaved(saved);
  return saved;
}
