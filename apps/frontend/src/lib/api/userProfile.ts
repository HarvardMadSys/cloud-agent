import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import { announceProfileSaved } from './profileEvents';
import type { Sent } from './sent';

const PROFILE = '/v1/agent/profile';

/** `companion_data_url` is the account's fixed Pokémon companion, shown when no photo is saved. */
export type UserProfile = Sent<ApiSchemas['ProfileResponse']>;

/** Leave out `image_data_url` to keep the saved picture; null removes it. */
type UserProfileUpdate = ApiSchemas['UpdateProfile'];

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
